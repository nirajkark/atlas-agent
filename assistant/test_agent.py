"""The combined agent with a fake model: the now/past notes, no network."""

import asyncio
import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from tdaq_common.trace import Trace

import agent
import routing


class Fake:
    """Replies `text` after 'calling' `tools` (recorded in the trace like the real bridge)."""

    def __init__(self, trace, text, tools, result=None):
        self.trace, self.text, self.tools = trace, text, tools
        self.result = result or {"state": "RUNNING", "run": 512345, "time": "09:45:28 CET"}

    async def ainvoke(self, state):
        for t in self.tools:
            self.trace.record(t, {}, self.result)
        mid = [ToolMessage(content=json.dumps(self.result), tool_call_id="t")] if self.tools else []
        return {"messages": [HumanMessage("q"), *mid, AIMessage(self.text)]}


def ask(question, text, tools, result=None):
    trace = Trace(path="")
    return asyncio.run(agent.answer(Fake(trace, text, tools, result), question, trace=trace))


def test_current_question_from_the_archive_is_marked():
    out = ask("Is ATLAS running?", "ATLAS is currently RUNNING (run 512345).",
              ["past_get_state_at"])
    assert out.endswith(routing.STALE)


def test_current_question_from_is_is_not_marked():
    out = ask("Is ATLAS running?", "ATLAS is currently RUNNING (run 512345).",
              ["now_get_run_state"])
    assert routing.CHECK not in out


def test_past_question_from_is_is_marked():
    out = ask("Was ATLAS running at 08:00 CERN time on 20 October 2025?", "ATLAS is RUNNING.",
              ["now_get_run_state"])
    assert out.endswith(routing.NOT_HISTORY)


def test_comparison_with_one_half_is_marked():
    out = ask("Is the run now the same as at 08:00 yesterday?", "Run 512345 is going.",
              ["now_get_run_state"])
    assert out.endswith(routing.HALF.format(read="current"))


def test_control_requests_get_no_note():
    out = ask("Stop the run", "", [])
    assert out == agent.CONTROL_REPLY


def test_load_key_checks_assistant_env_first(monkeypatch, tmp_path):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    (tmp_path / "assistant").mkdir()
    (tmp_path / "daq2").mkdir()
    (tmp_path / "assistant" / ".env").write_text("AIGW_API_KEY=sk-assistant-key\n")
    (tmp_path / "daq2" / ".env").write_text("AIGW_API_KEY=sk-daq2-key\n")
    monkeypatch.setattr(agent.backends, "ROOT", tmp_path)
    assert agent.load_key() == "sk-assistant-key"
