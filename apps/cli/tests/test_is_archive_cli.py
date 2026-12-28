"""CLI wrapper & REPL integration tests for `tdaq_cli.is_archive.app`."""

from __future__ import annotations

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from tdaq_agent.keys import MissingApiKeyError
from tdaq_agent.profiles import is_archive
from tdaq_cli import repl
from tdaq_cli.is_archive import app


def test_cli_flags_support_history_toggle_seed_profile_and_mcp_url():
    parser = app.build_arg_parser()
    a1 = parser.parse_args([])
    assert a1.model == "qwen3.8-27b-fp16"
    assert a1.history == "on" and a1.no_history is False and a1.seed == 0 and a1.profile == "full"
    assert a1.mcp_url is None

    a2 = parser.parse_args(
        [
            "--no-history",
            "-v",
            "-m",
            "qwen3-32b",
            "--seed",
            "7",
            "--profile",
            "run_control",
            "--mcp-url",
            "http://127.0.0.1:8002/mcp",
        ]
    )
    assert a2.no_history is True and a2.verbose is True and a2.model == "qwen3-32b"
    assert a2.seed == 7 and a2.profile == "run_control"
    assert a2.mcp_url == "http://127.0.0.1:8002/mcp"
    assert repl.history_enabled(a1) is True
    assert repl.history_enabled(a2) is False


def test_cli_main_turns_missing_api_key_into_clean_exit_1(monkeypatch, capsys):
    async def boom(_argv):
        raise MissingApiKeyError("AIGW_API_KEY not found (archive)")

    monkeypatch.setattr(app, "main", boom)
    with pytest.raises(SystemExit) as exc_info:
        app.cli_main([])
    assert exc_info.value.code == 1
    assert "AIGW_API_KEY not found (archive)" in capsys.readouterr().err


def test_repl_grounds_archive_followup_against_prior_tool_results():
    """Verify `run_repl` uses `ToolResultRingBuffer` when `build_policy().ground_with_prior=True`."""
    turn = {"n": 0}

    class TwoTurnArchiveAgent:
        async def ainvoke(self, state):
            turn["n"] += 1
            if turn["n"] == 1:
                tool_json = json.dumps({"available": True, "run_number": {"value": 512345}})
                return {
                    "messages": [
                        *state["messages"],
                        ToolMessage(content=tool_json, tool_call_id="call_1"),
                        AIMessage("ATLAS was in run 512345."),
                    ]
                }
            tool_json_2 = json.dumps({"available": True, "state": "RUNNING"})
            return {
                "messages": [
                    *state["messages"],
                    ToolMessage(content=tool_json_2, tool_call_id="call_2"),
                    AIMessage("Yes, during run 512345 ATLAS was RUNNING."),
                ]
            }

    inputs = iter(["What run was active?", "And was it running?", "/exit"])
    outputs: list[str] = []

    asyncio.run(
        repl.run_repl(
            TwoTurnArchiveAgent(),
            is_archive.build_policy(),
            service_name="is_archive",
            model="test-model",
            use_history=True,
            stamp_live=False,
            input_fn=lambda _p: next(inputs),
            output_fn=outputs.append,
        )
    )
    assert any("512345" in line and "[Check:" not in line for line in outputs[1:])
    assert outputs[-1] == "Yes, during run 512345 ATLAS was RUNNING."
