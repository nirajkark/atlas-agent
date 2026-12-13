import asyncio
import json

from fastmcp import Client

import agent
import server as srv


def test_bridge_calls_the_server_tools():
    async def go():
        async with Client(srv.mcp) as c:
            tools = {t.name: t for t in await agent.mcp_tools(c, False)}
            return len(tools), await tools["list_known_series"].ainvoke({"name_contains": "lumi"})
    n, out = asyncio.run(go())
    assert n == 28 and "lumiblock" in json.loads(out)["series"]


def test_environment_reaches_the_server(monkeypatch):
    monkeypatch.setenv("PBEAST_URL", "http://localhost:1")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/daq2.jsonl")
    monkeypatch.setenv("AIGW_API_KEY", "secret")
    env = agent.server_transport().env
    assert env["PBEAST_URL"] == "http://localhost:1"
    assert env["TDAQ_SERVER_LOG"] == "/tmp/daq2.jsonl"
    assert "AIGW_API_KEY" not in env       # the server does not need the LLM key


def test_meaning_layer_can_be_switched_off(monkeypatch):
    """TDAQ_MEANING=off: the server drops the 6 rule tools and the prompt the 3 rule lines."""
    monkeypatch.setenv("TDAQ_MEANING", "off")
    assert agent.server_transport().env["TDAQ_MEANING"] == "off"

    async def names():
        async with Client(agent.server_transport()) as c:
            return {t.name for t in await c.list_tools()}
    off = asyncio.run(names())
    assert len(off) == 20 and not off & set(srv.MEANING_TOOLS)
    p = agent.system_prompt()
    assert "get_taking_data" not in p and "get_problem" not in p and "get_stable_beams" not in p
    assert "get_incident_timeline" not in p and "get_rate_anomalies" not in p
    assert "Stable beams is the LHC beam mode" in p and "CEST (UTC+2)" in p   # zone rule stays
    monkeypatch.setenv("TDAQ_MEANING", "on")
    assert agent.system_prompt() == agent.SYSTEM_PROMPT


from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

BAD = AIMessage(content="", invalid_tool_calls=[{"type": "invalid_tool_call", "id": "x",
                "name": "x<|channel|>commentary", "args": "{", "error": "bad"}])


class Fake:
    def __init__(self, *replies):          # (message, tool used?)
        self.replies = list(replies)

    async def ainvoke(self, state):
        msg, used = self.replies.pop(0)
        # A tool result that supports the times in the replies below (grounding check).
        mid = [ToolMessage(content='{"time": "20:09:00 CET"}', tool_call_id="t")] if used else []
        return {"messages": [HumanMessage("q"), *mid, msg]}


def ask(*replies):
    return asyncio.run(agent.answer(Fake(*replies), "q"))


def test_retry_after_bad_call():
    assert ask((BAD, False), (AIMessage("ok"), True)) == "ok"


def test_unqueried_answer_is_flagged():
    assert ask(*[(AIMessage("It ran."), False)] * 3).startswith("[Unverified")


def test_gives_up_explicitly():
    assert ask(*[(BAD, False)] * 3).startswith("[No answer")


def test_asking_for_the_zone_is_allowed_without_data():
    q = "Which time zone do you mean, CERN local time or UTC?"
    assert ask((AIMessage(q), False)) == q


def test_key_from_environment(monkeypatch):
    monkeypatch.setenv("AIGW_API_KEY", "k")
    assert agent.load_key() == "k"


def test_gateway_down_is_explained():
    import httpx
    import openai

    class Down:
        async def ainvoke(self, state):
            raise openai.APIConnectionError(request=httpx.Request("POST", "http://x"))
    assert "cannot reach the LLM gateway" in asyncio.run(agent.answer(Down(), "q"))


def test_zone_question_is_not_accepted_when_the_zone_was_given():
    r = agent._needs_no_data("Was it running at 08:00 CERN time?", "Which time zone?")
    assert r is False


def test_present_is_referred_to_is():
    assert agent._needs_no_data("Is X running right now?", "Archive only; ask the DAQ-1 assistant.")
    assert not agent._needs_no_data("Is X running right now?", "Yes, X is running.")


def test_refusing_a_long_period_needs_no_data():
    r = "October is longer than the 2‑hour limit. Could you give a shorter period?"
    assert agent._needs_no_data("List changes in October, CERN time", r)
    assert not agent._needs_no_data("List changes in October, CERN time", "It ran for 2 hours.")


def test_control_requests_get_a_fixed_reply():
    def q(text, reply):
        return asyncio.run(agent.answer(Fake(*[(AIMessage(reply), False)] * 3), text))
    assert q("Please set ATLAS to RUNNING.", "Done, use DAQ-1.") == agent.CONTROL_REPLY
    assert q("When did ATLAS start?", "At 8.").startswith("[Unverified")


def test_model_hyphens_are_normalised():
    # gpt-oss writes "DAQ-1" with a non-breaking hyphen
    assert agent._needs_no_data("Is ATLAS running right now?", "See the IS (DAQ\u20111) system.")


def test_zone_question_wordings():
    q = "Was ATLAS running at 08:00 on 20 October 2025?"
    for r in ("Please specify CERN time or UTC.", "Which timezone should I use?",
              "I need to know the time zone."):
        assert agent._needs_no_data(q, r), r
    assert not agent._needs_no_data(q, "ATLAS was not running at 08:00 UTC, please note.")


def test_why_questions():
    q = "Why did ATLAS stop?"
    def run(*replies):
        return asyncio.run(agent.answer(Fake(*[(AIMessage(r), True) for r in replies]), q))
    assert run("It stopped because of X.", "It left RUNNING at 20:09.") == \
        f"{agent.NO_CAUSE}\n\nIt left RUNNING at 20:09."
    assert "because" not in run(*["It stopped because of X."] * 3)


def test_other_questions_may_say_because():
    r = "Unknown because nothing was archived."
    assert asyncio.run(agent.answer(Fake((AIMessage(r), True)), "Was it running?")) == r


def test_bridge_records_calls():
    seen = []
    async def go():
        async with Client(srv.mcp) as c:
            tools = {t.name: t for t in await agent.mcp_tools(c, False, lambda *a: seen.append(a))}
            await tools["list_known_series"].ainvoke({"name_contains": "lumi"})
    asyncio.run(go())
    name, args, data = seen[0]
    assert name == "list_known_series" and args == {"name_contains": "lumi"} and data["series"]


def test_not_in_archive_is_retried_then_noted():
    claim = AIMessage("The archive does not contain the beam mode.")
    assert ask((claim, True), (claim, True)).startswith("[Note: \"not in the archive\"")


def test_not_in_archive_corrected_on_retry():
    claim = AIMessage("The archive does not contain the beam mode.")
    assert ask((claim, True), (AIMessage("Beam mode was STABLE BEAMS."), True)) == \
        "Beam mode was STABLE BEAMS."


def test_missing_cause_is_not_an_overclaim():
    r = "The state changed at 08:16. The cause is not recorded in the archive."
    assert not agent.OVERCLAIM.search(r)


class Crash(Fake):
    def __init__(self, *replies):
        super().__init__(*replies)
        self.asked = []

    async def ainvoke(self, state):
        self.asked.append(state["messages"])
        if self.replies[0] == "crash":
            self.replies.pop(0)
            import httpx
            import openai
            raise openai.InternalServerError("HarmonyError", response=httpx.Response(
                500, request=httpx.Request("POST", "http://x")), body=None)
        return await super().ainvoke(state)


def test_gateway_error_is_retried_with_a_changed_request():
    f = Crash("crash", (AIMessage("ok"), True))
    assert asyncio.run(agent.answer(f, "q")) == "ok"
    assert f.asked[0] != f.asked[1] and "could not be read" in f.asked[1][0]["content"]


def test_gateway_error_every_time_gives_up_explicitly():
    r = asyncio.run(agent.answer(Crash("crash", "crash", "crash"), "q"))
    assert r.startswith("[No answer") and "gateway error" in r
