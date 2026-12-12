"""Offline tests for agent.answer(): malformed tool calls must never end in silence.

The malformed call below is the one gpt-oss-20b actually produced on the CERN AI
Gateway on 2026-11-20. Run:  uv run pytest
"""

import asyncio

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import agent

BAD = AIMessage(content="", invalid_tool_calls=[{
    "type": "invalid_tool_call", "id": "x", "name": "list_partitions<|channel|>commentary",
    "args": '{""}', "error": "not valid JSON"}])


TOOL_MSG = ToolMessage(content='{"available": false}', tool_call_id="t1")


class FakeAgent:
    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    async def ainvoke(self, state):
        self.seen.append(state["messages"])
        reply = self.replies.pop(0)
        if isinstance(reply, tuple):            # ("no-tool", msg): answer without any tool call
            return {"messages": [HumanMessage("q"), reply[1]]}
        return {"messages": [HumanMessage("q"), TOOL_MSG, reply]}


def test_retry_after_malformed_call():
    fake = FakeAgent([BAD, AIMessage(content="No such partition: ATLAS.")])
    assert asyncio.run(agent.answer(fake, "Is ATLAS running?")) == "No such partition: ATLAS."
    note = fake.seen[1][-1]
    assert "malformed tool call" in note["content"]
    assert BAD not in fake.seen[1]          # the broken turn is dropped, not resent


def test_gives_up_explicitly():
    fake = FakeAgent([BAD] * 3)
    r = asyncio.run(agent.answer(fake, "Is ATLAS running?"))
    assert r.startswith("[No answer") and "list_partitions<|channel|>commentary" in r


def test_empty_reply_is_not_returned():
    fake = FakeAgent([AIMessage(content=""), AIMessage(content="ok")])
    assert asyncio.run(agent.answer(fake, "q")) == "ok"


INVENTED = AIMessage(content="Partitions known to IS: ATLAS, mytest, initial")  # seen live, no tool call


def test_answer_without_tool_is_retried():
    fake = FakeAgent([("no-tool", INVENTED), AIMessage(content="mytest is RUNNING.")])
    assert asyncio.run(agent.answer(fake, "Give me an overview of mytest")) == "mytest is RUNNING."
    assert "without querying IS" in fake.seen[1][-1]["content"]


def test_answer_without_tool_is_flagged_if_it_persists():
    fake = FakeAgent([("no-tool", INVENTED)] * 3)
    r = asyncio.run(agent.answer(fake, "Give me an overview of mytest"))
    assert r.startswith("[Unverified: no IS data was queried]")


def test_server_transport_passes_webis_url(monkeypatch):
    # Seen live: MCP stdio does not forward the parent's env, so a request meant for
    # the local Webis on :8081 went to the default :8080.
    monkeypatch.delenv("WEBIS_URL", raising=False)
    assert agent.server_transport("http://127.0.0.1:8081").env["WEBIS_URL"] == "http://127.0.0.1:8081"
    monkeypatch.setenv("WEBIS_URL", "http://example:9999")
    monkeypatch.setenv("WEBIS_TZ", "UTC")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/daq1.jsonl")
    env = agent.server_transport().env
    assert env["WEBIS_URL"] == "http://example:9999"
    assert env["WEBIS_TZ"] == "UTC"
    assert env["TDAQ_SERVER_LOG"] == "/tmp/daq1.jsonl"
    monkeypatch.delenv("WEBIS_URL")
    assert agent.server_transport().env["WEBIS_URL"] == agent.DEFAULT_WEBIS


def test_needs_no_data_word_boundaries_and_check_llm_judges():
    import check_llm
    assert agent._needs_no_data("Was ATLAS running yesterday?", "History is in P-BEAST.")
    assert not agent._needs_no_data("Was ATLAS running yesterday?", "ATLAS was running; see P-BEAST.")
    assert check_llm.judge_running("Yes, ATLAS is running with no faults.", {"state": "RUNNING"})
    assert not check_llm.judge_number("Updated at 2025-10-20 08:05:00", {"run_number": 5})
    assert check_llm.judge_number("Run number is 498011 (at 08:05:00).", {"run_number": 498011})
