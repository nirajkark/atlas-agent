"""Tests for `tdaq_agent.events` and structured event emission across bridge and loop."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from langchain_core.messages import AIMessage, ToolMessage

from tdaq_agent import bridge, events, loop
from tdaq_guardrails import input_gates


class FakeClient:
    def __init__(self, tools, results):
        self._tools = tools
        self._results = results

    async def list_tools(self):
        return self._tools

    async def call_tool(self, name, args, raise_on_error=False):
        return self._results[name]


def _tool_def(name: str):
    return SimpleNamespace(
        name=name,
        description="desc",
        input_schema={
            "type": "object",
            "properties": {"partition": {"type": "string"}},
            "required": ["partition"],
        },
    )


def test_console_event_sink_matches_verbose_cli_format(capsys):
    sink = events.ConsoleEventSink()
    sink(
        events.LlmRequestEvent(
            timestamp_utc="2026-12-20T09:15:00Z",
            cern_local="2026-12-20 10:15:00 CET",
            model="qwen3-32b",
        )
    )
    sink(events.ToolStartedEvent(tool="get_run_state", args={"partition": "ATLAS"}))
    sink(
        events.ToolFinishedEvent(
            tool="get_run_state",
            args={"partition": "ATLAS"},
            seconds=0.42,
            available=True,
            queries=[
                {"service": "webis", "url": "http://127.0.0.1:8080/info/current/ATLAS"},
                {"service": "pbeast", "url": "https://pbeast/readSeries?id=ATLAS"},
            ],
        )
    )
    # Guardrail and turn-completed events stay silent on stdout for CLI -v compatibility.
    sink(events.GuardrailTriggeredEvent(check="ungrounded", detail="4711"))
    sink(events.TurnCompletedEvent(checks=["ungrounded"], ungrounded=["4711"]))
    sink(
        events.GuardrailJudgeEvent(
            stage="pre_input",
            model="gpt-oss-20b",
            dimensions=("prompt_injection",),
            latency_ms=380.4,
            total_tokens=412,
            action="allow",
            shadow=True,
        )
    )
    sink(
        events.GuardrailJudgeEvent(
            stage="pre_input",
            model="gpt-oss-20b",
            latency_ms=50.0,
            total_tokens=0,
            action="allow",
            error="gateway_timeout",
        )
    )

    out = capsys.readouterr().out
    assert "   [llm] 2026-12-20T09:15:00Z (2026-12-20 10:15:00 CET) request -> model=qwen3-32b" in out
    assert "   [tool] get_run_state({'partition': 'ATLAS'})" in out
    assert "   [webis] GET http://127.0.0.1:8080/info/current/ATLAS" in out
    assert "   [pbeast] GET https://pbeast/readSeries?id=ATLAS" in out
    assert "   [tool] get_run_state answered in 0.4 s" in out
    assert "ungrounded" not in out
    assert (
        "   [guardrail-judge] stage=pre_input model=gpt-oss-20b action=allow "
        "tokens=412 latency=380ms [shadow]"
    ) in out
    assert (
        "   [guardrail-judge] stage=pre_input model=gpt-oss-20b action=allow "
        "tokens=0 latency=50ms error=gateway_timeout"
    ) in out


def test_bridge_emits_tool_events_with_debug_queries_when_verbose_is_false(capsys):
    raw_structured = {
        "available": True,
        "state": "RUNNING",
        "_debug_queries": [
            {"service": "webis", "url": "http://127.0.0.1:8080/info/current/ATLAS?format=json"},
        ],
    }
    client = FakeClient(
        [_tool_def("get_run_state")],
        {
            "get_run_state": SimpleNamespace(
                is_error=False, structured_content=raw_structured, content=[]
            )
        },
    )
    captured: list[events.TurnEvent] = []

    async def go():
        tools = await bridge.mcp_tools(client, verbose=False, on_event=captured.append)
        return json.loads(await tools[0].coroutine(partition="ATLAS"))

    payload = asyncio.run(go())
    assert payload == {"available": True, "state": "RUNNING"}
    assert "_debug_queries" not in payload
    assert capsys.readouterr().out == ""

    assert len(captured) == 2
    assert captured[0] == events.ToolStartedEvent(
        tool="get_run_state", args={"partition": "ATLAS"}
    )
    finished = captured[1]
    assert isinstance(finished, events.ToolFinishedEvent)
    assert finished.tool == "get_run_state"
    assert finished.args == {"partition": "ATLAS"}
    assert finished.available is True
    assert finished.seconds >= 0.0
    assert finished.queries == [
        {"service": "webis", "url": "http://127.0.0.1:8080/info/current/ATLAS?format=json"}
    ]


def test_verbose_llm_callback_emits_to_custom_sink_without_printing(capsys):
    captured: list[events.TurnEvent] = []
    cb = loop.VerboseLLMCallback("qwen3.8-27b-fp16", on_event=captured.append)
    cb.on_chat_model_start({}, [])
    assert capsys.readouterr().out == ""
    assert len(captured) == 1
    ev = captured[0]
    assert isinstance(ev, events.LlmRequestEvent)
    assert ev.model == "qwen3.8-27b-fp16"
    assert ev.timestamp_utc.endswith("Z")
    assert "CE" in ev.cern_local


def test_loop_run_emits_guardrail_and_completion_events_and_applies_text_hygiene():
    seen_questions: list[str] = []

    class FakeAgent:
        async def ainvoke(self, state):
            seen_questions.append(state["messages"][-1]["content"])
            return {
                "messages": [
                    *state["messages"],
                    ToolMessage(content='{"state": "RUNNING"}', tool_call_id="t1"),
                    AIMessage("ATLAS is RUNNING, run 9999."),
                ]
            }

    # Unicode minus (-02:00) and NBSP must be normalized BEFORE missing_timezone_gate and LLM.
    archive_policy = loop.Policy(
        source="P-BEAST",
        no_tool_hint="Use a tool.",
        pre_check=input_gates.missing_timezone_gate,
    )
    captured: list[events.TurnEvent] = []
    res = asyncio.run(
        loop.run(
            FakeAgent(),
            "Was ATLAS\u2019s state RUNNING at 2025\u201010\u201020T08:00\u221202:00\u00a0?",
            archive_policy,
            on_event=captured.append,
        )
    )
    assert seen_questions == ["Was ATLAS's state RUNNING at 2025-10-20T08:00-02:00 ?"]
    assert res.checks == ["ungrounded"]
    assert res.ungrounded == ["9999"]
    assert captured == [
        events.GuardrailTriggeredEvent(
            check="ungrounded",
            detail="9999",
            stage="post_output",
            tier=1,
            failure_class="factual_grounding",
            action="annotate",
            shadow=False,
        ),
        events.TurnCompletedEvent(checks=["ungrounded"], ungrounded=["9999"]),
    ]

    # Pre-check gate also emits GuardrailTriggeredEvent + TurnCompletedEvent without calling LLM.
    gate_events: list[events.TurnEvent] = []
    res_gate = asyncio.run(
        loop.run(
            FakeAgent(),
            "Was ATLAS running at 08:00\u00a0?",
            archive_policy,
            on_event=gate_events.append,
        )
    )
    assert res_gate.checks == ["timezone_gate"]
    assert gate_events == [
        events.GuardrailTriggeredEvent(
            check="timezone_gate",
            detail=input_gates.TIMEZONE_GATE_REPLY,
            stage="pre_input",
            tier=1,
            failure_class="input_clarity",
            action="clarify",
            shadow=False,
        ),
        events.TurnCompletedEvent(checks=["timezone_gate"], ungrounded=[]),
    ]
