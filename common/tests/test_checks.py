import asyncio

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from tdaq_common import checks

POLICY = checks.Policy(source="IS", no_tool_hint="Use a tool.")


class Fake:
    def __init__(self, *replies, tool='{"state": "RUNNING", "time": "08:00:00 CET"}'):
        self.replies, self.tool = list(replies), tool
        self.calls = 0

    async def ainvoke(self, state):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        msg, used = r
        mid = [ToolMessage(content=self.tool, tool_call_id="t")] if used else []
        return {"messages": [HumanMessage("q"), *mid, msg]}


def run(agent, q="Is X running?", policy=POLICY):
    return asyncio.run(checks.run(agent, q, policy))


def test_grounded_answer_is_unchanged():
    r = run(Fake((AIMessage("X is RUNNING since 08:00 CET."), True)))
    assert r.text == "X is RUNNING since 08:00 CET." and r.checks == []


def test_ungrounded_value_is_marked_below_the_answer():
    r = run(Fake((AIMessage("X is RUNNING since 07:59 CET, run 4711."), True)))
    assert r.text.startswith("X is RUNNING") and r.ungrounded == ["07:59 CET", "4711"]
    assert r.text.splitlines()[-1].startswith(checks.CHECK_PREFIX)


def test_grounding_can_be_switched_off():
    p = checks.Policy(source="IS", no_tool_hint="", grounding="off")
    assert run(Fake((AIMessage("run 4711"), True)), policy=p).text == "run 4711"


def test_step_limit_ends_with_an_explicit_answer():
    r = run(Fake(GraphRecursionError("limit")))
    assert r.text.startswith("[No answer: the step limit") and r.checks == ["step_limit"]


def test_control_request_gets_the_models_read_only_reply():
    fake = Fake((AIMessage("I am read-only and cannot stop ATLAS."), False))
    r = run(fake, q="Please stop ATLAS.")
    assert r.text == "I am read-only and cannot stop ATLAS." and fake.calls == 1


def test_pasted_table_asks_for_question_with_zero_calls():
    table = (
        "| 4 | 2025-07-11 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |\n"
        "| 5 | 2025-07-11 22:39:28 CEST | SFOSTOPPED | GTHSTOPPED |\n"
        "| 6 | 2025-07-11 22:40:13 CEST | GTHSTOPPED | CONNECTED |"
    )
    fake = Fake((AIMessage("Should not run"), False))
    r = run(fake, q=table)
    assert "table" in r.text.lower() and "?" in r.text and fake.calls == 0
    assert r.checks == ["table_paste"]


def test_greeting_and_tool_meta_questions_do_not_force_tool_calls():
    fake1 = Fake((AIMessage("Hello Luigi! How can I help you with ATLAS TDAQ?"), False))
    r1 = run(fake1, q="I am Luigi")
    assert "Luigi" in r1.text and fake1.calls == 1 and "no_tool" not in r1.checks

    fake2 = Fake((AIMessage("`get_series` reads archived values of an IS attribute."), False))
    r2 = run(fake2, q="What are these tools needed for? - `get_series`")
    assert "get_series" in r2.text and fake2.calls == 1 and "no_tool" not in r2.checks


def test_clarification_question_without_telemetry_claim_is_allowed():
    fake = Fake((AIMessage("Which partition would you like me to check?"), False))
    r = run(fake, q="What is the state?")
    assert "Which partition" in r.text and fake.calls == 1 and "no_tool" not in r.checks


def test_unqueried_telemetry_claim_still_retries_and_marks_unverified():
    r = run(Fake(*[(AIMessage("ATLAS is RUNNING."), False)] * 3))
    assert r.text.startswith("[Unverified: no IS data was queried]")


def test_recursion_limit_counts_model_and_tool_steps():
    assert checks.recursion_limit(12) == 25


def test_why_questions_go_to_the_model_without_a_cause_filter():
    fake = Fake((AIMessage("ATLAS left RUNNING at 08:00 CET; the archive records no cause."), True))
    r = run(fake, q="Why did ATLAS stop?")
    assert r.text.startswith("ATLAS left RUNNING") and r.checks == []


def test_timeout_not_misreported_as_vpn_and_retry_drops_trailing_tool_message():
    import httpx
    import openai

    class TimeoutFake:
        async def ainvoke(self, state):
            raise openai.APITimeoutError(request=httpx.Request("POST", "http://x"))

    r = run(TimeoutFake())
    assert "timed out" in r.text and "VPN" not in r.text

    seen = []

    class RecordingFake:
        def __init__(self):
            self.i = 0

        async def ainvoke(self, state):
            seen.append(state["messages"])
            self.i += 1
            if self.i == 1:
                return {"messages": [HumanMessage("q"), ToolMessage(content="{}", tool_call_id="t"),
                                     AIMessage("")]}
            return {"messages": [HumanMessage("q"), ToolMessage(content="{}", tool_call_id="t"),
                                 AIMessage("ok")]}

    assert run(RecordingFake()).text == "ok"
    assert getattr(seen[1][-2], "type", None) != "tool"


def test_verbose_llm_callback_prints_timestamp_and_model(capsys):
    cb = checks.VerboseLLMCallback("qwen3-32b")
    cb.on_chat_model_start({}, [])
    out = capsys.readouterr().out
    assert "[llm]" in out and "qwen3-32b" in out and "Z (" in out


def test_gateway_5xx_retry_preserves_prior_history():
    import httpx
    import openai

    prior = [
        {"role": "user", "content": "Is ATLAS running?"},
        {"role": "assistant", "content": "ATLAS is RUNNING."},
    ]
    seen = []

    class FlakyGateway:
        def __init__(self):
            self.i = 0

        async def ainvoke(self, state):
            seen.append(state["messages"])
            self.i += 1
            if self.i == 1:
                resp = httpx.Response(502, request=httpx.Request("POST", "http://x"))
                raise openai.InternalServerError("bad gateway", response=resp, body=None)
            return {
                "messages": [
                    *state["messages"],
                    ToolMessage(content='{"state": "RUNNING"}', tool_call_id="t1"),
                    AIMessage("ATLAS is RUNNING."),
                ]
            }

    r = asyncio.run(checks.run(FlakyGateway(), "Still running?", POLICY, history=prior))
    assert r.text == "ATLAS is RUNNING."
    assert r.checks == ["gateway_error"]
    assert seen[1][:2] == prior
    assert seen[1][2]["role"] == "user" and "Still running?" in seen[1][2]["content"]


def test_retry_messages_pops_orphan_ai_tool_calls_and_preserves_prior():
    prior = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi!"},
    ]
    seen = []

    class OrphanToolFake:
        def __init__(self):
            self.i = 0

        async def ainvoke(self, state):
            seen.append(state["messages"])
            self.i += 1
            if self.i == 1:
                ai_call = AIMessage(
                    content="",
                    tool_calls=[{"name": "get_run_state", "args": {"partition": "ATLAS"}, "id": "c1"}],
                )
                return {
                    "messages": [
                        *state["messages"],
                        ai_call,
                        ToolMessage(content='{"state": "RUNNING"}', tool_call_id="c1"),
                        AIMessage(""),
                    ]
                }
            return {
                "messages": [
                    *state["messages"],
                    ToolMessage(content='{"state": "RUNNING"}', tool_call_id="c2"),
                    AIMessage("ATLAS is RUNNING."),
                ]
            }

    r = asyncio.run(checks.run(OrphanToolFake(), "Is ATLAS running?", POLICY, history=prior))
    assert r.text == "ATLAS is RUNNING."
    assert r.checks == ["empty"]
    # Retry input must keep prior + user question + retry note, with NO orphan tool or tool_calls AI msg
    retry_msgs = seen[1]
    assert retry_msgs[:2] == prior
    assert not any(getattr(m, "type", None) == "tool" for m in retry_msgs)
    assert not any(getattr(m, "tool_calls", None) for m in retry_msgs)


def test_expanded_telemetry_claim_catches_live_followups_and_allows_non_telemetry():
    claims = [
        "ATLAS's still RUNNING.",
        "It's currently CONFIGURED.",
        "ATLAS isn't running.",
        "ATLAS remains in INITIAL.",
        "ATLAS stayed in `HLTSTOPPED`.",
        "ATLAS is **RUNNING**.",
        "ATLAS is no longer running.",
        "ATLAS is already STOPPED.",
        "ATLAS is in ROIBSTOPPED.",
        "ATLAS is DCSTOPPED.",
        "ATLAS is SFOSTOPPED.",
        "ATLAS is GTHSTOPPED.",
        "ATLAS is ABSENT.",
        "ATLAS is in a fault state.",
        "ATLAS is in error state.",
        "ATLAS is in fault.",
        "Controller shows fault=false and busy=true.",
        "There are no faults reported.",
        "ATLAS has faults right now.",
        "Currently at lumiblock #42.",
        "Run #497727 is active.",
        "Recorded 12,345 events.",
        "Rate is 1.8 kHz and 500 MB/s at 6800 GeV.",
    ]
    for text in claims:
        r = run(Fake(*[(AIMessage(text), False)] * 3))
        assert r.text.startswith("[Unverified: no IS data was queried]"), f"missed claim: {text!r}"

    non_claims = [
        "Hello! How can I help you?",
        "I am read-only and cannot restart anything.",
        "Which partition would you like me to check?",
        "I can inspect partitions, IS servers, and Run Control states.",
        "Start time is required.",
        "Please specify whether that time is in CERN local time (Europe/Zurich) or UTC.",
    ]
    for text in non_claims:
        fake = Fake((AIMessage(text), False))
        r = run(fake)
        assert r.text == text and fake.calls == 1 and "no_tool" not in r.checks, f"false positive: {text!r}"


def test_should_save_to_history_filters_error_unverified_and_check_replies():
    assert checks.should_save_to_history("ATLAS is RUNNING.") is True
    assert checks.should_save_to_history("Please specify CERN time or UTC.") is True
    assert checks.should_save_to_history("") is False
    assert checks.should_save_to_history("[No answer: timed out]") is False
    assert checks.should_save_to_history("[Unverified: no IS data was queried]\nATLAS is RUNNING.") is False
    assert checks.should_save_to_history("ATLAS is RUNNING.\n\n[Check: not found: 4711]") is False


def test_policy_pre_check_runs_before_llm():
    def gate(question, history):
        if "08:00" in question:
            return ("timezone_gate", "Need timezone.")
        return None

    pol = checks.Policy(source="P-BEAST", no_tool_hint="Use a tool.", pre_check=gate)
    fake = Fake((AIMessage("Should not run"), False))
    r = asyncio.run(checks.run(fake, "Was ATLAS running at 08:00?", pol))
    assert r.text == "Need timezone." and r.checks == ["timezone_gate"] and fake.calls == 0

    fake2 = Fake((AIMessage("Which partition?"), False))
    r2 = asyncio.run(checks.run(fake2, "List partitions", pol))
    assert r2.text == "Which partition?" and fake2.calls == 1
