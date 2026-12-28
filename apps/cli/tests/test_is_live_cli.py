"""Tests for `tdaq_cli.is_live.prompt` and `tdaq_cli.is_live.app`."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime

import pytest
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from langchain_core.messages import AIMessage, HumanMessage

from tdaq_agent.keys import MissingApiKeyError
from tdaq_agent.session import record_history_turn
from tdaq_cli.is_live import app, prompt
from tdaq_cli.repl import history_enabled


class FakeAgent:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    async def ainvoke(self, state):
        self.calls += 1
        return {"messages": [HumanMessage("q"), AIMessage(self.reply)]}


def test_build_policy_targets_is_source_and_reads_grounding_lazily(monkeypatch):
    monkeypatch.delenv("TDAQ_GROUNDING", raising=False)
    p1 = app.build_policy()
    assert p1.source == "IS"
    assert p1.ground_with_prior is False
    assert p1.grounding == "mark"

    monkeypatch.setenv("TDAQ_GROUNDING", "off")
    p2 = app.build_policy()
    assert p2.grounding == "off"


def test_cli_flags_support_history_toggle_seed_webis_profile_and_mcp_url():
    parser = app.build_arg_parser()
    a1 = parser.parse_args([])
    assert history_enabled(a1) is True
    assert a1.seed == 0
    assert a1.profile == "full"
    assert a1.mcp_url is None

    a2 = parser.parse_args(
        [
            "--no-history",
            "-v",
            "-m",
            "qwen3-32b",
            "--seed",
            "42",
            "-w",
            "http://127.0.0.1:9090",
            "--profile",
            "run_control",
            "--mcp-url",
            "http://127.0.0.1:8001/mcp",
        ]
    )
    assert history_enabled(a2) is False
    assert a2.verbose is True
    assert a2.model == "qwen3-32b"
    assert a2.seed == 42
    assert a2.webis == "http://127.0.0.1:9090"
    assert a2.profile == "run_control"
    assert a2.mcp_url == "http://127.0.0.1:8001/mcp"


def test_table_paste_is_handled_without_invoking_llm():
    fake = FakeAgent("Should not run")
    table = "| 4 | 2025-07-11 | HLTSTOPPED |\n| 5 | 2025-07-11 | GTHSTOPPED |"
    reply = asyncio.run(app.answer(fake, table))
    assert "table" in reply.lower() and fake.calls == 0


def test_greeting_and_tool_help_do_not_force_tool_calls():
    fake = FakeAgent("Hello Luigi! Which partition would you like to inspect?")
    reply = asyncio.run(app.answer(fake, "I am Luigi"))
    assert "Luigi" in reply and fake.calls == 1


def test_real_partition_names_are_added_to_the_prompt():
    p = prompt.prompt_with_partitions(["initial", "my_daq1"])
    assert p.startswith(prompt.SYSTEM_PROMPT)
    assert "initial, my_daq1." in p and "do not ask which partition" in p
    assert prompt.prompt_with_partitions([]) == prompt.SYSTEM_PROMPT

    many = prompt.prompt_with_partitions([f"p{i}" for i in range(80)])
    assert "(first 50 of 80)" in many and "p49" in many and "p50," not in many


def test_prompt_vocabulary_is_scoped_to_live_is_and_covers_error_reasons():
    assert prompt.SYSTEM_PROMPT.endswith(prompt.VOCABULARY)
    assert "P-BEAST" not in prompt.VOCABULARY
    assert "daq2" not in prompt.VOCABULARY
    assert "possible_typo" in prompt.SYSTEM_PROMPT
    assert "partition_not_in_is" in prompt.SYSTEM_PROMPT


def test_known_partitions_reads_the_list_partitions_tool():
    class Res:
        structured_content = {"partitions": ["initial", "my_daq1"], "total": 2}

    class FakeClient:
        async def call_tool(self, name, args):
            assert name == "list_partitions"
            return Res()

    class DownClient:
        async def call_tool(self, name, args):
            raise RuntimeError("webis down")

    assert asyncio.run(app.known_partitions(FakeClient())) == ["initial", "my_daq1"]
    assert asyncio.run(app.known_partitions(DownClient())) == []


def test_server_transport_supports_stdio_allowlist_and_streamable_http(monkeypatch):
    monkeypatch.setenv("AIGW_API_KEY", "super-secret-llm-key")
    monkeypatch.setenv("UNRELATED_SECRET", "must-not-leak")
    monkeypatch.setenv("WEBIS_TZ", "Europe/Zurich")
    monkeypatch.setenv("WEBIS_TIMEOUT", "12")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/is-live.jsonl")

    tr = app.server_transport("http://webis.local:8080/")
    assert isinstance(tr, StdioTransport)
    assert tr.command == sys.executable
    assert tr.args == ["-m", "tdaq_is_live.server", "--transport", "stdio"]
    assert tr.env == {
        "WEBIS_URL": "http://webis.local:8080",
        "WEBIS_TZ": "Europe/Zurich",
        "WEBIS_TIMEOUT": "12",
        "TDAQ_SERVER_LOG": "/tmp/is-live.jsonl",
    }
    assert "AIGW_API_KEY" not in tr.env
    assert "UNRELATED_SECRET" not in tr.env

    tr_rc = app.server_transport(profile="run_control")
    assert isinstance(tr_rc, StdioTransport)
    assert tr_rc.args == [
        "-m",
        "tdaq_is_live.server",
        "--transport",
        "stdio",
        "--profile",
        "run_control",
    ]

    tr_http = app.server_transport(mcp_url="http://127.0.0.1:8001/mcp")
    assert isinstance(tr_http, StreamableHttpTransport)
    assert str(tr_http.url) == "http://127.0.0.1:8001/mcp"


def test_load_key_does_not_read_sibling_env_files(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir(parents=True)
    (fake_repo / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")

    svc_dir = fake_repo / "services" / "is_live"
    svc_dir.mkdir(parents=True)
    sibling_dir = fake_repo / "services" / "is_archive"
    sibling_dir.mkdir(parents=True)
    (sibling_dir / ".env").write_text("AIGW_API_KEY=from-sibling-is-archive\n")

    # Verify real env_files() never points at is_archive
    real_files = app.env_files()
    assert all("is_archive" not in p.parts for p in real_files)
    assert any(str(p).endswith("services/is_live/.env") for p in real_files)

    # Patch app.HERE inside fake_repo so app.load_key() resolves inside fake_repo
    fake_here = fake_repo / "apps" / "cli" / "src" / "tdaq_cli" / "is_live"
    fake_here.mkdir(parents=True)
    monkeypatch.setattr(app, "HERE", fake_here)

    # Sibling services/is_archive/.env must NOT be read
    with pytest.raises(MissingApiKeyError, match="AIGW_API_KEY not found"):
        app.load_key()

    # Service-local services/is_live/.env is read
    (svc_dir / ".env").write_text("AIGW_API_KEY=from-is-live\n")
    assert app.load_key() == "from-is-live"

    # Repo root .env takes precedence over service .env
    (fake_repo / ".env").write_text("AIGW_API_KEY=from-repo-root\n")
    assert app.load_key() == "from-repo-root"


def test_cli_main_turns_missing_api_key_into_clean_exit_1(monkeypatch, capsys):
    async def boom(_argv):
        raise MissingApiKeyError("AIGW_API_KEY not found (test)")

    monkeypatch.setattr(app, "main", boom)
    with pytest.raises(SystemExit) as exc_info:
        app.cli_main([])
    assert exc_info.value.code == 1
    assert "AIGW_API_KEY not found (test)" in capsys.readouterr().err


def test_record_history_turn_filters_bad_replies_and_stamps_live_snapshots():
    hist: list[dict[str, str]] = []
    now = datetime(2026, 12, 20, 9, 15, 0, tzinfo=UTC)

    assert record_history_turn(hist, "q1", "[No answer: timeout]", stamp_live=True, now=now) is False
    assert (
        record_history_turn(
            hist,
            "q2",
            "[Unverified: no IS data was queried]\nATLAS is RUNNING.",
            stamp_live=True,
            now=now,
        )
        is False
    )
    assert (
        record_history_turn(
            hist,
            "q3",
            "ATLAS is RUNNING.\n\n[Check: not found: 999]",
            stamp_live=True,
            now=now,
        )
        is False
    )
    assert hist == []

    clean_reply = "ATLAS is running in Physics mode."
    assert record_history_turn(hist, "Is ATLAS running?", clean_reply, stamp_live=True, now=now) is True
    assert len(hist) == 2
    assert hist[0] == {"role": "user", "content": "Is ATLAS running?"}
    assert hist[1]["role"] == "assistant"
    assert hist[1]["content"].startswith(clean_reply)
    assert "[Live snapshot at 2026-12-20 10:15:00 CET" in hist[1]["content"]
    assert "call a tool to re-check current status]" in hist[1]["content"]
