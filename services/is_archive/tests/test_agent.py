"""Unit tests for `tdaq_is_archive.agent` and `tdaq_is_archive.prompt`."""

from __future__ import annotations

import asyncio
import json
import sys

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from tdaq_is_archive import agent, prompt
from tdaq_runtime.agent import cli, keys


class FakeAgent:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    async def ainvoke(self, state):
        self.calls += 1
        return {"messages": [HumanMessage("q"), AIMessage(self.reply)]}


def test_cli_flags_support_history_toggle_seed_and_profile():
    parser = agent.build_arg_parser()
    a1 = parser.parse_args([])
    assert a1.model == "qwen3.8-27b-fp16"
    assert a1.history == "on" and a1.no_history is False and a1.seed == 0 and a1.profile == "full"

    a2 = parser.parse_args(
        ["--no-history", "-v", "-m", "qwen3-32b", "--seed", "7", "--profile", "run_control"]
    )
    assert a2.no_history is True and a2.verbose is True and a2.model == "qwen3-32b"
    assert a2.seed == 7 and a2.profile == "run_control"
    assert cli.history_enabled(a1) is True
    assert cli.history_enabled(a2) is False


def test_server_transport_uses_module_stdio_and_allowlisted_env(monkeypatch):
    monkeypatch.setenv("PBEAST_URL", "https://pbeast.example/api")
    monkeypatch.setenv("PBEAST_CA_BUNDLE", "/tmp/ca.pem")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/log.jsonl")
    monkeypatch.setenv("AIGW_API_KEY", "secret-must-not-leak")

    tr = agent.server_transport()
    assert tr.command == sys.executable
    assert tr.args == ["-m", "tdaq_is_archive.server", "--transport", "stdio"]
    assert tr.env == {
        "PBEAST_URL": "https://pbeast.example/api",
        "PBEAST_CA_BUNDLE": "/tmp/ca.pem",
        "TDAQ_SERVER_LOG": "/tmp/log.jsonl",
    }
    assert "AIGW_API_KEY" not in tr.env

    tr_rc = agent.server_transport(profile="run_control")
    assert tr_rc.args == [
        "-m",
        "tdaq_is_archive.server",
        "--transport",
        "stdio",
        "--profile",
        "run_control",
    ]


def test_default_env_files_excludes_sibling_is_live():
    files = keys.default_env_files(agent.SERVICE_DIR)
    assert len(files) == 2
    assert files[0].name == ".env"
    assert files[1] == agent.SERVICE_DIR / ".env"
    assert all("is_live" not in f.parts for f in files)


def test_policy_enables_ground_with_prior_for_archive_followups():
    assert agent.POLICY.source == "P-BEAST"
    assert agent.POLICY.ground_with_prior is True


def test_pasted_table_greeting_and_tool_meta_skip_dummy_calls():
    fake = FakeAgent("Should not run")
    table = (
        "| 4 | 2025-07-11 22:39:23 CEST | HLTSTOPPED | SFOSTOPPED |\n"
        "| 5 | 2025-07-11 22:39:28 CEST | SFOSTOPPED | GTHSTOPPED |"
    )
    r_tbl = asyncio.run(agent.answer(fake, table))
    assert "table" in r_tbl.lower() and fake.calls == 0

    fake_greet = FakeAgent("Hello Luigi! How can I help you query P-BEAST?")
    r_g = asyncio.run(agent.answer(fake_greet, "I am Luigi"))
    assert "Luigi" in r_g and fake_greet.calls == 1

    fake_meta = FakeAgent("`get_series` fetches raw archived points for one IS attribute.")
    r_m = asyncio.run(agent.answer(fake_meta, "what these tools are needed for? - `get_series`"))
    assert "get_series" in r_m and fake_meta.calls == 1


def test_prompt_counts_a_bare_partition_name_as_naming_it():
    """"Was ATLAS running ...?" names the partition; the agent must not ask which one."""
    p = prompt.SYSTEM_PROMPT
    assert "Never assume ATLAS" in p
    assert '("Was\n   ATLAS running ...?" names ATLAS)' in p


def test_prompt_includes_scoped_archive_vocabulary_without_webis_clutter():
    assert prompt.SYSTEM_PROMPT.endswith(prompt.VOCABULARY)
    assert "webis" not in prompt.VOCABULARY.lower()
    assert "P-BEAST" in prompt.VOCABULARY


def test_missing_timezone_gate_and_history_followup():
    fake = FakeAgent("Should not run on Turn 1")
    history: list[dict[str, str]] = []
    q1 = "Was ATLAS running at 08:00 on 20 October 2025?"
    r1 = asyncio.run(agent.answer(fake, q1, history=history))
    assert fake.calls == 0
    assert "CERN local time" in r1 and "UTC" in r1
    assert agent.record_history_turn(history, q1, r1) is True
    assert len(history) == 2

    class FollowUpAgent:
        def __init__(self):
            self.calls = 0
            self.seen_messages = None

        async def ainvoke(self, state):
            self.calls += 1
            self.seen_messages = state["messages"]
            return {"messages": [*state["messages"], AIMessage("Checking ATLAS at 08:00 CERN time.")]}

    f2 = FollowUpAgent()
    r2 = asyncio.run(agent.answer(f2, "CERN time", history=history))
    assert f2.calls == 1 and "08:00 CERN time" in r2
    assert f2.seen_messages[0]["content"] == q1
    assert f2.seen_messages[-1]["content"] == "CERN time"

    f3 = FakeAgent("Which partition?")
    r3 = asyncio.run(agent.answer(f3, "Was it running at 08:00 UTC on 20 October 2025?"))
    assert f3.calls == 1 and r3 == "Which partition?"


def test_record_history_turn_filters_bad_replies_without_live_stamp():
    hist: list[dict[str, str]] = []
    assert agent.record_history_turn(hist, "q1", "[No answer: timeout]") is False
    assert (
        agent.record_history_turn(hist, "q2", "[Unverified: no P-BEAST data was queried]\nATLAS was RUNNING.")
        is False
    )
    assert (
        agent.record_history_turn(hist, "q3", "ATLAS was RUNNING.\n\n[Check: not found: 999]")
        is False
    )
    assert hist == []

    assert (
        agent.record_history_turn(hist, "q4", "ATLAS was RUNNING at 2025-10-20 08:00:00 CEST.")
        is True
    )
    assert hist == [
        {"role": "user", "content": "q4"},
        {"role": "assistant", "content": "ATLAS was RUNNING at 2025-10-20 08:00:00 CEST."},
    ]


def test_repl_grounds_archive_followup_against_prior_tool_results():
    """Verify `run_repl` uses `ToolResultRingBuffer` when `POLICY.ground_with_prior=True`."""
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
            # Turn 2 uses a new tool call (e.g. a different metric) while also referencing run 512345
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
        cli.run_repl(
            TwoTurnArchiveAgent(),
            agent.POLICY,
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
