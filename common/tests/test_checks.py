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
