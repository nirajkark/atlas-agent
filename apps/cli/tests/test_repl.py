"""Tests for `tdaq_cli.repl`: flags, terminal paste coalescing, history, and REPL."""

from __future__ import annotations

import asyncio
import json
import os
import select
import sys
from datetime import UTC, datetime

from langchain_core.messages import AIMessage, ToolMessage

from tdaq_agent import loop
from tdaq_agent.trace import Trace
from tdaq_cli import repl


def test_build_arg_parser_flags_mcp_url_and_env_default(monkeypatch):
    monkeypatch.delenv("TDAQ_HISTORY", raising=False)
    parser = repl.build_arg_parser("Test agent")
    a1 = parser.parse_args([])
    assert a1.model == "qwen3.8-27b-fp16"
    assert a1.history == "on" and a1.no_history is False and a1.seed == 0
    assert a1.mcp_url is None
    assert repl.history_enabled(a1) is True

    a2 = parser.parse_args(
        [
            "--no-history",
            "-v",
            "-m",
            "qwen3-32b",
            "--seed",
            "42",
            "--mcp-url",
            "http://127.0.0.1:8001/mcp",
            "-q",
            "hi",
        ]
    )
    assert a2.no_history is True and a2.verbose is True and a2.model == "qwen3-32b"
    assert a2.seed == 42 and a2.question == "hi"
    assert a2.mcp_url == "http://127.0.0.1:8001/mcp"
    assert repl.history_enabled(a2) is False

    monkeypatch.setenv("TDAQ_HISTORY", "off")
    parser_off = repl.build_arg_parser(
        "Test agent",
        extra_args=lambda ap: ap.add_argument("-w", "--webis", default="http://127.0.0.1:8080"),
    )
    a3 = parser_off.parse_args([])
    assert a3.history == "off" and repl.history_enabled(a3) is False
    assert a3.webis == "http://127.0.0.1:8080"


def test_build_arg_parser_guardrails_and_judge_model_flags(monkeypatch):
    monkeypatch.delenv("TDAQ_GUARDRAILS_MODE", raising=False)
    monkeypatch.delenv("TDAQ_GROUNDING", raising=False)
    monkeypatch.delenv("TDAQ_JUDGE_MODEL", raising=False)

    parser = repl.build_arg_parser("Test agent")
    defaults = parser.parse_args([])
    assert defaults.guardrails == "deterministic"
    assert defaults.judge_model == "gpt-oss-20b"

    custom = parser.parse_args(["--guardrails", "hybrid", "--judge-model", "qwen3-judge"])
    assert custom.guardrails == "hybrid"
    assert custom.judge_model == "qwen3-judge"


def test_run_repl_drops_blocked_turns_from_history():
    from tdaq_guardrails.pipeline import GuardrailPipeline
    from tdaq_guardrails.policy import GuardrailConfig, PolicySpec
    from tdaq_guardrails.types import GuardrailMode

    seen_history_lengths: list[int] = []

    class DummyAgent:
        async def ainvoke(self, state):
            seen_history_lengths.append(len(state["messages"]) - 1)
            return {"messages": [*state["messages"], AIMessage("Hello!")]}

    spec = PolicySpec(
        service_id="is_live",
        source_name="IS",
        scope_description="live IS",
        no_tool_hint="Use tool.",
    )
    pipe = GuardrailPipeline(spec, GuardrailConfig(mode=GuardrailMode.DETERMINISTIC))
    policy = loop.Policy.from_spec(spec)
    inputs = iter(["Check \u202e ATLAS", "Hello", "/exit"])
    outputs: list[str] = []

    asyncio.run(
        repl.run_repl(
            DummyAgent(),
            policy,
            service_name="is_live",
            model="test-model",
            use_history=True,
            input_fn=lambda _p: next(inputs),
            output_fn=outputs.append,
            guardrails=pipe,
        )
    )
    # Turn 1 was blocked by BiDi Unicode -> 0 LLM calls and NOT saved to history -> Turn 2 sees history len 0.
    assert seen_history_lengths == [0]
    assert "blocked" in outputs[1].lower()
    assert outputs[2] == "Hello!"


def test_record_history_turn_bounds_turns_filters_bad_and_stamps_live():
    now = datetime(2026, 12, 20, 9, 15, 0, tzinfo=UTC)
    hist: list[dict[str, str]] = []

    assert (
        repl.record_history_turn(hist, "q", "[No answer: timeout]", stamp_live=True, now=now)
        is False
    )
    assert (
        repl.record_history_turn(hist, "q", "Bad [Check: not found: 9]", stamp_live=True, now=now)
        is False
    )
    assert hist == []

    for i in range(8):
        assert (
            repl.record_history_turn(hist, f"q{i}", f"reply {i}", stamp_live=True, now=now)
            is True
        )

    assert len(hist) == 2 * repl.MAX_HISTORY_TURNS
    assert hist[0]["content"] == "q2"
    assert hist[-1]["content"].startswith("reply 7")
    assert "[Live snapshot at 2026-12-20 10:15:00 CET" in hist[-1]["content"]


def test_tool_result_ring_buffer_caps_at_six_turns():
    ring = repl.ToolResultRingBuffer(max_turns=6)
    for i in range(8):
        ring.append([{"turn": i}])
    assert len(ring) == 6
    assert [d["turn"] for d in ring.flatten()] == [2, 3, 4, 5, 6, 7]
    ring.clear()
    assert len(ring) == 0 and ring.flatten() == []


def test_run_repl_handles_commands_history_toggle_live_stamp_and_archive_ring(tmp_path):
    turn1_tool = json.dumps({
        "available": True,
        "state": "RUNNING",
        "run_number": 512345,
        "value": 92345.6,
        "time": {"cern_local": "2025-10-20 08:00:00 CEST", "utc": "2025-10-20 06:00:00 UTC"},
    })
    turn2_tool = json.dumps({"available": True, "unit": "kHz"})
    seen_history_lengths: list[int] = []

    class ScriptedAgent:
        def __init__(self) -> None:
            self.step = 0

        async def ainvoke(self, state):
            self.step += 1
            seen_history_lengths.append(len(state["messages"]) - 1)
            if self.step == 1:
                return {
                    "messages": [
                        *state["messages"],
                        ToolMessage(content=turn1_tool, tool_call_id="t1"),
                        AIMessage("Run 512345 was RUNNING at 08:00 CEST with rate 92,346 Hz."),
                    ]
                }
            if self.step == 2:
                return {
                    "messages": [
                        *state["messages"],
                        ToolMessage(content=turn2_tool, tool_call_id="t2"),
                        AIMessage("In Run 512345 at 08:00 CEST, ATLAS was RUNNING at 92 kHz."),
                    ]
                }
            return {
                "messages": [
                    *state["messages"],
                    AIMessage("Hello!"),
                ]
            }

    inputs = iter([
        "Status of ATLAS?",
        "Repeat in kHz",
        "/history off",
        "Hi",
        "/history on",
        "/reset",
        "Hi again",
        "/exit",
    ])
    outputs: list[str] = []
    trace_file = tmp_path / "trace.jsonl"
    trace = Trace(path=str(trace_file), model="gpt-oss-20b")
    policy = loop.Policy(source="P-BEAST", no_tool_hint="Use a tool.", ground_with_prior=True)

    asyncio.run(
        repl.run_repl(
            ScriptedAgent(),
            policy,
            service_name="DAQ-2 agent",
            model="gpt-oss-20b",
            use_history=True,
            stamp_live=False,
            trace=trace,
            input_fn=lambda _prompt: next(inputs),
            output_fn=outputs.append,
        )
    )

    assert seen_history_lengths == [0, 2, 0, 0]
    assert outputs[0].startswith("DAQ-2 agent (gpt-oss-20b, history=ON).")
    assert outputs[2] == "In Run 512345 at 08:00 CEST, ATLAS was RUNNING at 92 kHz."
    assert "(Conversation history disabled.)" in outputs
    assert "(Conversation history enabled.)" in outputs
    assert "(Conversation history cleared.)" in outputs
    assert len(trace_file.read_text().splitlines()) == 4


def test_read_terminal_input_coalesces_tty_paste_and_handles_non_tty(monkeypatch):
    class FakeStdin:
        def __init__(self, tty: bool) -> None:
            self._tty = tty

        def isatty(self) -> bool:
            return self._tty

        def fileno(self) -> int:
            return 0

    monkeypatch.setattr("builtins.input", lambda _prompt: "  first line  ")
    monkeypatch.setattr(sys, "stdin", FakeStdin(tty=False))
    assert repl.read_terminal_input("> ") == "first line"

    monkeypatch.setattr(sys, "stdin", FakeStdin(tty=True))
    reads = [b"second line\r\nthird line\n", b""]
    ready_seq = [([0], [], []), ([], [], [])]
    monkeypatch.setattr(select, "select", lambda *_a, **_kw: ready_seq.pop(0))
    monkeypatch.setattr(os, "read", lambda _fd, _n: reads.pop(0))
    assert repl.read_terminal_input("> ") == "first line  \nsecond line\nthird line"
