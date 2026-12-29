"""Tests for `tdaq_agent.factory`: `AgentConfig`, `build_agent`, `run_turn`, lazy grounding."""

from __future__ import annotations

import asyncio
import json

from langchain_core.messages import AIMessage, ToolMessage

from tdaq_agent import events, factory, loop
from tdaq_agent.trace import Trace


def test_default_grounding_mode_is_lazy_at_call_time(monkeypatch):
    monkeypatch.delenv("TDAQ_GROUNDING", raising=False)
    assert factory.default_grounding_mode() == "mark"

    monkeypatch.setenv("TDAQ_GROUNDING", "off")
    assert factory.default_grounding_mode() == "off"

    monkeypatch.setenv("TDAQ_GROUNDING", "  OFF  ")
    assert factory.default_grounding_mode() == "off"

    monkeypatch.setenv("TDAQ_GROUNDING", "mark")
    assert factory.default_grounding_mode() == "mark"

    monkeypatch.setenv("TDAQ_GROUNDING", "unexpected")
    assert factory.default_grounding_mode() == "mark"


def test_agent_config_defaults_and_hides_api_key_in_repr():
    cfg = factory.AgentConfig(model="qwen3.8-27b-fp16", api_key="sk-top-secret")
    assert cfg.base_url == "https://aigw.cern.ch/"
    assert cfg.temperature == 0
    assert cfg.timeout == 120
    assert cfg.max_retries == 1
    assert cfg.seed == 0
    assert cfg.verbose is False
    assert cfg.on_event is None
    assert "sk-top-secret" not in repr(cfg)


def test_build_agent_wires_config_callbacks_and_recursion_limit(monkeypatch):
    captured: dict = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured["llm_kwargs"] = kwargs

    class FakeGraph:
        def with_config(self, **kwargs):
            captured["graph_config"] = kwargs
            return self

    def fake_create_agent(llm, tools, *, system_prompt):
        captured["llm"] = llm
        captured["tools"] = tools
        captured["system_prompt"] = system_prompt
        return FakeGraph()

    monkeypatch.setattr(factory, "ChatOpenAI", FakeChatOpenAI)
    monkeypatch.setattr(factory, "create_agent", fake_create_agent)

    # 1. Silent config: no callbacks attached.
    cfg_quiet = factory.AgentConfig(
        model="qwen3.8-27b-fp16",
        api_key="sk-1",
        seed=None,
        verbose=False,
    )
    factory.build_agent(cfg_quiet, ["tool_a"], system_prompt="SYS")
    assert captured["llm_kwargs"]["model"] == "qwen3.8-27b-fp16"
    assert captured["llm_kwargs"]["api_key"] == "sk-1"
    assert captured["llm_kwargs"]["base_url"] == "https://aigw.cern.ch/"
    assert "seed" not in captured["llm_kwargs"]
    assert "callbacks" not in captured["llm_kwargs"]
    assert captured["tools"] == ["tool_a"]
    assert captured["system_prompt"] == "SYS"
    assert captured["graph_config"] == {"recursion_limit": loop.recursion_limit()}

    # 2. Custom on_event sink attaches VerboseLLMCallback even when verbose=False.
    seen_events: list[events.TurnEvent] = []
    cfg_events = factory.AgentConfig(
        model="qwen3-32b",
        api_key="sk-2",
        seed=7,
        verbose=False,
        on_event=seen_events.append,
    )
    factory.build_agent(cfg_events, [], system_prompt="SYS2")
    assert captured["llm_kwargs"]["seed"] == 7
    cbs = captured["llm_kwargs"]["callbacks"]
    assert len(cbs) == 1 and isinstance(cbs[0], loop.VerboseLLMCallback)
    cbs[0].on_chat_model_start({}, [])
    assert len(seen_events) == 1 and isinstance(seen_events[0], events.LlmRequestEvent)
    assert seen_events[0].model == "qwen3-32b"

    # 3. verbose=True without on_event attaches ConsoleEventSink.
    cfg_verbose = factory.AgentConfig(model="qwen3-32b", api_key="sk-3", verbose=True)
    factory.build_agent(cfg_verbose, [], system_prompt="SYS3")
    cbs_v = captured["llm_kwargs"]["callbacks"]
    assert len(cbs_v) == 1 and isinstance(cbs_v[0]._on_event, events.ConsoleEventSink)


def test_run_turn_integrates_trace_history_prior_tools_and_events(tmp_path):
    prior_tool = {"available": True, "state": "RUNNING", "run_number": 512345}

    class FakeAgent:
        async def ainvoke(self, state):
            return {
                "messages": [
                    *state["messages"],
                    ToolMessage(content='{"available": true}', tool_call_id="t1"),
                    AIMessage("Run 512345 is RUNNING."),
                ]
            }

    trace_path = tmp_path / "turn.jsonl"
    trace = Trace(path=str(trace_path), model="qwen3.8-27b-fp16")
    policy = loop.Policy(source="P-BEAST", no_tool_hint="Use a tool.", ground_with_prior=True)
    seen: list[events.TurnEvent] = []

    res = asyncio.run(
        factory.run_turn(
            FakeAgent(),
            "Repeat run number",
            policy,
            trace=trace,
            history=[{"role": "user", "content": "Status?"}, {"role": "assistant", "content": "OK"}],
            prior_tool_results=[prior_tool],
            on_event=seen.append,
        )
    )
    assert res.text == "Run 512345 is RUNNING."
    assert res.checks == []
    assert seen == [events.TurnCompletedEvent(checks=[], ungrounded=[])]

    lines = [json.loads(line) for line in trace_path.read_text().splitlines()]
    assert len(lines) == 1
    assert lines[0]["question"] == "Repeat run number"
    assert lines[0]["answer"] == "Run 512345 is RUNNING."
