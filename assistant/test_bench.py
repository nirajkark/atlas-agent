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
