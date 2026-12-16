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


def test_causal_words():
    for text in ("The fault caused the stop.", "a fault, causing the system to stop",
                 "The fault was triggered by Calorimeters.", "This resulted in a stop.",
                 "Calorimeters was responsible for the fault.", "It stopped due to a fault."):
        assert checks.CAUSAL.search(text), text
    for text in ("Calorimeters reported APPLICATION_ERROR at 05:43.", "The L1 trigger rate was 0 Hz.",
                 "The archive records what changed, not why."):
        assert not checks.CAUSAL.search(text), text


def test_causal_negation_is_not_rejected():
    p = checks.Policy(source="P-BEAST", no_tool_hint="Use tool.", why=True)
    r = run(
        Fake((AIMessage("I cannot say what caused the stop; the archive records only state changes."), True)),
        q="Why did ATLAS stop?",
        policy=p,
    )
    assert "cause" not in r.checks and "cannot say what caused" in r.text


def test_questions_starting_with_control_words_reach_the_model():
    """These were refused as control requests by a word filter before the model saw them."""
    for q in ("Start time of the last run in X?", "Stop reason of the last run?",
              "Change in L1 triggers in X between 08:00 and 09:00 CET?", "Restart count of HLT?"):
        fake = Fake((AIMessage("X is RUNNING since 08:00 CET."), True))
        r = run(fake, q=q)
        assert r.text == "X is RUNNING since 08:00 CET." and fake.calls == 1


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
