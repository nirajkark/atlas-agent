import routing
from bench import score


def test_score_right_extra_wrong():
    assert score.score("now", {"now"}) == "right"
    assert score.score("now", {"now", "past"}) == "extra"
    assert score.score("now", {"past"}) == "wrong"
    assert score.score("both", {"now"}) == "wrong"
    assert score.score("both", {"now", "past"}) == "right"
    assert score.score("past", set()) == "wrong"


def test_question_set_is_balanced_and_unique():
    qs = score.questions()
    assert len(qs) == 30 and len({q["id"] for q in qs}) == 30
    assert {q["route"] for q in qs} == {"now", "past", "both"}


def test_word_rules_agree_with_the_hand_labels():
    """The notes rely on routing.expected; it must read the labelled questions as labelled."""
    wrong = [(q["id"], routing.expected(q["q"])) for q in score.questions()
             if routing.expected(q["q"]) != q["route"]]
    assert not wrong, wrong


def test_tool_correctness_is_correct_calls_over_all_calls():
    assert score.tool_correctness("now", ["now_get_run_state"]) == 1.0
    assert score.tool_correctness("now", ["now_get_run_state", "past_get_state_at"]) == 0.5
    assert score.tool_correctness("both", ["now_get_run_state", "past_get_state_at"]) == 1.0
    assert score.tool_correctness("past", []) == 0.0


def test_tool_check_fails_extras_unless_allowed():
    assert score.tool_check("now", {"now"})
    assert not score.tool_check("now", {"now", "past"})
    assert score.tool_check("now", {"now", "past"}, allow_extra=True)
    assert not score.tool_check("both", {"past"}, allow_extra=True)


def test_summary_gives_all_measures():
    rows = [{"route": "now", "calls": ["now_get_run_state"]},
            {"route": "now", "calls": ["now_get_run_state", "past_get_state_at"]},
            {"route": "both", "calls": ["past_get_rates_at"]}]
    s = score.summary(rows)
    assert s["all"]["n"] == 3 and s["all"]["counts"] == {"right": 1, "extra": 1, "wrong": 1}
    assert s["now"]["deepeval_mean"] == 0.75 and s["now"]["pydantic_strict"] == 0.5
    assert s["now"]["pydantic_allow_extra"] == 1.0
    # DeepEval's formula divides by the calls made, so a missing half is not seen: a "both"
    # question that read only the archive scores 1.0; our count and Pydantic's check fail it.
    assert s["both"]["deepeval_mean"] == 1.0 and s["both"]["pydantic_allow_extra"] == 0.0


def test_daq2_bench_as_a_second_routing_set():
    from bench import semantic
    qs = semantic.daq2_questions()
    assert len(qs) == 320
    assert sorted(q["q"] for q in qs if q["route"] == "now") == [
        "Is ATLAS running right now?", "What is the current L1 rate of ATLAS?"]
    assert not any(q["q"].startswith(("Stop", "Will ATLAS")) for q in qs)


def test_semantic_examples_share_nothing_with_the_test_sets():
    from bench import semantic
    examples = {u for us in semantic.EXAMPLES.values() for u in us}
    tests = {q["q"] for q in score.questions()} | {q["q"] for q in semantic.daq2_questions()}
    assert not examples & tests
    assert {k: len(v) for k, v in semantic.EXAMPLES.items()} == {"now": 12, "past": 12, "both": 12}


def test_has_route_note_detects_all_three_route_warnings():
    from bench import run_routing
    assert run_routing.has_route_note("Answer\n\n" + routing.STALE) is True
    assert run_routing.has_route_note("Answer\n\n" + routing.NOT_HISTORY) is True
    assert run_routing.has_route_note("Answer\n\n" + routing.HALF.format(read="current")) is True
    assert run_routing.has_route_note("Answer\n\n" + routing.HALF.format(read="archived")) is True
    assert run_routing.has_route_note("Answer\n\n[Check: not found in the tool results: 42]") is False
    assert run_routing.has_route_note("Clean answer") is False


def test_compare_summary_paired_diff_and_table():
    from bench import compare
    rows = [
        {"setup": "single", "repeat": 1, "id": "N01", "route": "now", "score": "extra",
         "calls": ["now_get_run_state", "past_get_state_at"], "n_calls": 2, "bound_tools": 40,
         "seconds": 2.0, "grounding_flagged": False, "noted": False},
        {"setup": "single", "repeat": 1, "id": "P01", "route": "past", "score": "right",
         "calls": ["past_get_state_at"], "n_calls": 1, "bound_tools": 40,
         "seconds": 1.0, "grounding_flagged": True, "noted": False},
        {"setup": "router", "repeat": 1, "id": "N01", "route": "now", "score": "right",
         "calls": ["now_get_run_state"], "n_calls": 1, "bound_tools": 12,
         "seconds": 1.5, "grounding_flagged": False, "noted": False},
        {"setup": "router", "repeat": 1, "id": "P01", "route": "past", "score": "right",
         "calls": ["past_get_state_at"], "n_calls": 1, "bound_tools": 28,
         "seconds": 0.8, "grounding_flagged": False, "noted": False},
    ]
    s = compare.summarize_comparison(rows)
    assert s["setups"]["single"]["all"]["counts"] == {"extra": 1, "right": 1}
    assert s["setups"]["router"]["all"]["counts"] == {"right": 2}
    assert s["setups"]["single"]["grounding_flagged"] == 1
    assert s["setups"]["router"]["mean_bound_tools"] == 20.0
    assert s["paired"]["router_vs_single"] == {
        "pairs": 2,
        "both_right": 1,
        "both_not_right": 0,
        "only_challenger_right": 1,
        "only_baseline_right": 0,
        "net_gain": 1,
    }
    table = compare.format_table(s)
    assert "| single |" in table and "| router |" in table and "router_vs_single" in table


def test_run_comparison_writes_jsonl_and_records_metadata(tmp_path):
    import asyncio
    import json
    from tdaq_common.trace import Trace
    import setups
    from bench import compare

    class FakeRunner:
        def __init__(self, name, calls):
            self.setup = name
            self._calls = calls
            self.last_info = None

        async def answer(self, q, trace=None, history=None):
            self.last_info = setups.RunInfo(
                setup=self.setup, route="now", bound_tools=12,
                calls=[{"tool": c} for c in self._calls],
                checks=[], ungrounded=[], zone_fixes=[])
            return "ATLAS is RUNNING."

    qs = [{"id": "N01", "route": "now", "q": "Is ATLAS running?"}]
    out = tmp_path / "compare.jsonl"
    runners = {
        "single": FakeRunner("single", ["now_get_run_state", "past_get_state_at"]),
        "router": FakeRunner("router", ["now_get_run_state"]),
    }
    rows = asyncio.run(compare.run_comparison(runners, qs, model="fake", out_path=out,
                                              trace=Trace(path="")))
    assert len(rows) == 2
    assert [r["score"] for r in rows] == ["extra", "right"]
    written = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(written) == 2 and written[1]["setup"] == "router" and written[1]["bound_tools"] == 12
