import asyncio

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from tdaq_common import checks

POLICY = checks.Policy(source="IS", no_tool_hint="Use a tool.", control_reply="I can't control.")


class Fake:
    def __init__(self, *replies, tool='{"state": "RUNNING", "time": "08:00:00 CET"}'):
        self.replies, self.tool = list(replies), tool

    async def ainvoke(self, state):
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
    p = checks.Policy(source="IS", no_tool_hint="", control_reply="", grounding="off")
    assert run(Fake((AIMessage("run 4711"), True)), policy=p).text == "run 4711"


def test_step_limit_ends_with_an_explicit_answer():
    r = run(Fake(GraphRecursionError("limit")))
    assert r.text.startswith("[No answer: the step limit") and r.checks == ["step_limit"]


def test_control_requests_are_refused_without_data():
    r = run(Fake((AIMessage("Done."), False)), q="Please stop ATLAS.")
    assert r.text == "I can't control."


def test_unqueried_answer_is_marked_with_the_source():
    r = run(Fake(*[(AIMessage("It runs."), False)] * 3))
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


def test_recorded_stop_reason_allowed_on_why_question():
    """ISS-012: quoting StopWhileBeamInfo 'caused by LHC' from tool output must pass."""
    p = checks.Policy(source="P-BEAST", no_tool_hint="Use tool.", control_reply="No.", why=True)
    tool_json = ('{"events": [{"kind": "stop_reason", "caused_by": "LHC", '
                 '"text": "Stop reason recorded by Run Control: BeamDump (caused by LHC)"}]}')
    reply = "Stop reason recorded by Run Control: BeamDump (caused by LHC)."
    r = run(Fake((AIMessage(reply), True), tool=tool_json), q="Why did ATLAS stop?", policy=p)
    assert "BeamDump (caused by LHC)" in r.text and "cause" not in r.checks


def test_causal_negation_is_not_rejected():
    """ISS-028: honest disclaimer 'cannot say what caused it' must not trigger CAUSAL."""
    p = checks.Policy(source="P-BEAST", no_tool_hint="Use tool.", control_reply="No.", why=True)
    r = run(Fake((AIMessage("I cannot say what caused the stop; the archive records only state changes."), True)),
            q="Why did ATLAS stop?", policy=p)
    assert "cause" not in r.checks and "cannot say what caused" in r.text


def test_control_expanded_verbs_and_no_false_positive_on_start_by():
    """ISS-028: disable/clear/kill/abort/shutdown blocked; 'Start by telling me...' allowed."""
    for cmd in ("Disable the L1 trigger", "Clear the fault on ATLAS", "Kill the partition",
                "Abort the current run", "Shutdown ATLAS"):
        r = run(Fake((AIMessage("Should not be called"), True)), q=cmd)
        assert r.text == "I can't control."
    r = run(Fake((AIMessage("X is RUNNING."), True)), q="Start by telling me the state of X.")
    assert r.text == "X is RUNNING."


def test_timeout_not_misreported_as_vpn_and_retry_drops_trailing_tool_message():
    """ISS-028: APITimeoutError gets timeout message; retry never leaves ToolMessage before user."""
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


def test_sticky_flags_reset_and_overclaim_still_checks_causal():
    """ISS-028: failed attempt after unverified does not print [Unverified]; overclaim checks why."""
    r = run(Fake((AIMessage("guessed"), False), (AIMessage(""), False), (AIMessage(""), False)))
    assert r.text.startswith("[No answer")

    p = checks.Policy(source="P-BEAST", no_tool_hint="Use tool.", control_reply="No.",
                      overclaim=True, overclaim_hint="Retry.", why=True)
    bad = AIMessage("The archive does not contain it because of a network outage.")
    r2 = run(Fake((bad, True), (bad, True), (bad, True)), q="Why did it stop?", policy=p)
    assert "network outage" not in r2.text and "cause" in r2.checks
