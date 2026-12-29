"""Tests for headless Process 2 agent profiles (`tdaq_agent.profiles.{is_live,is_archive}`)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from datetime import UTC, datetime

import pytest
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from langchain_core.messages import AIMessage, HumanMessage

from tdaq_agent.keys import MissingApiKeyError
from tdaq_agent.profiles import is_archive, is_live
from tdaq_agent.session import record_history_turn


class FakeAgent:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    async def ainvoke(self, state):
        self.calls += 1
        return {"messages": [HumanMessage("q"), AIMessage(self.reply)]}


def test_importing_headless_profiles_loads_zero_cli_or_readline():
    forbidden = ("readline", "tdaq_cli", "tdaq_is_live", "tdaq_is_archive", "tdaq_server_core")
    code = (
        "import sys; "
        "import tdaq_agent.profiles.is_live, tdaq_agent.profiles.is_archive; "
        f"bad = [m for m in {forbidden!r} if m in sys.modules]; "
        "assert not bad, f'Forbidden modules loaded: {bad}'; "
        "print('OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.stdout.strip() == "OK"


# ------------------------------------------------------------------ is_live profile


def test_is_live_build_policy_targets_is_and_reads_grounding_lazily(monkeypatch):
    monkeypatch.delenv("TDAQ_GROUNDING", raising=False)
    p1 = is_live.build_policy()
    assert p1.source == "IS"
    assert p1.ground_with_prior is False
    assert p1.grounding == "mark"

    monkeypatch.setenv("TDAQ_GROUNDING", "off")
    assert is_live.build_policy().grounding == "off"


def test_is_live_table_paste_and_greeting():
    fake = FakeAgent("Should not run")
    table = "| 4 | 2025-07-11 | HLTSTOPPED |\n| 5 | 2025-07-11 | GTHSTOPPED |"
    reply = asyncio.run(is_live.answer(fake, table))
    assert "table" in reply.lower() and fake.calls == 0

    fake_greet = FakeAgent("Hello Luigi! Which partition would you like to inspect?")
    reply_g = asyncio.run(is_live.answer(fake_greet, "I am Luigi"))
    assert "Luigi" in reply_g and fake_greet.calls == 1


def test_is_live_prompt_partitions_and_vocabulary():
    p = is_live.prompt_with_partitions(["initial", "my_daq1"])
    assert p.startswith(is_live.SYSTEM_PROMPT)
    assert "initial, my_daq1." in p and "do not ask which partition" in p
    assert is_live.prompt_with_partitions([]) == is_live.SYSTEM_PROMPT

    many = is_live.prompt_with_partitions([f"p{i}" for i in range(80)])
    assert "(first 50 of 80)" in many and "p49" in many and "p50," not in many

    assert is_live.SYSTEM_PROMPT.endswith(is_live.VOCABULARY)
    assert "P-BEAST" not in is_live.VOCABULARY
    assert "possible_typo" in is_live.SYSTEM_PROMPT
    assert "partition_not_in_is" in is_live.SYSTEM_PROMPT


def test_is_live_known_partitions_reads_list_partitions_tool():
    class Res:
        structured_content = {"partitions": ["initial", "my_daq1"], "total": 2}

    class FakeClient:
        async def call_tool(self, name, args):
            assert name == "list_partitions"
            return Res()

    class DownClient:
        async def call_tool(self, name, args):
            raise RuntimeError("webis down")

    assert asyncio.run(is_live.known_partitions(FakeClient())) == ["initial", "my_daq1"]
    assert asyncio.run(is_live.known_partitions(DownClient())) == []


def test_is_live_server_transport_stdio_allowlist_and_http(monkeypatch):
    monkeypatch.setenv("AIGW_API_KEY", "super-secret-llm-key")
    monkeypatch.setenv("UNRELATED_SECRET", "must-not-leak")
    monkeypatch.setenv("WEBIS_TZ", "Europe/Zurich")
    monkeypatch.setenv("WEBIS_TIMEOUT", "12")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/is-live.jsonl")

    tr = is_live.server_transport("http://webis.local:8080/")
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

    tr_rc = is_live.server_transport(profile="run_control")
    assert isinstance(tr_rc, StdioTransport)
    assert tr_rc.args == [
        "-m",
        "tdaq_is_live.server",
        "--transport",
        "stdio",
        "--profile",
        "run_control",
    ]

    tr_http = is_live.server_transport(mcp_url="http://127.0.0.1:8001/mcp")
    assert isinstance(tr_http, StreamableHttpTransport)
    assert str(tr_http.url) == "http://127.0.0.1:8001/mcp"


def test_is_live_load_key_excludes_sibling_env_files(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir(parents=True)
    (fake_repo / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")

    svc_dir = fake_repo / "services" / "is_live"
    svc_dir.mkdir(parents=True)
    sibling_dir = fake_repo / "services" / "is_archive"
    sibling_dir.mkdir(parents=True)
    (sibling_dir / ".env").write_text("AIGW_API_KEY=from-sibling-is-archive\n")

    real_files = is_live.env_files()
    assert all("is_archive" not in p.parts for p in real_files)
    assert any(str(p).endswith("services/is_live/.env") for p in real_files)

    with pytest.raises(MissingApiKeyError, match="AIGW_API_KEY not found"):
        is_live.load_key(repo_root=fake_repo)

    (svc_dir / ".env").write_text("AIGW_API_KEY=from-is-live\n")
    assert is_live.load_key(repo_root=fake_repo) == "from-is-live"

    (fake_repo / ".env").write_text("AIGW_API_KEY=from-repo-root\n")
    assert is_live.load_key(repo_root=fake_repo) == "from-repo-root"


def test_is_live_record_history_turn_stamps_live_snapshots():
    hist: list[dict[str, str]] = []
    now = datetime(2026, 12, 20, 9, 15, 0, tzinfo=UTC)

    assert record_history_turn(hist, "q1", "[No answer: timeout]", stamp_live=True, now=now) is False
    assert (
        record_history_turn(
            hist, "q2", "[Unverified: no IS data was queried]\nATLAS is RUNNING.", stamp_live=True, now=now
        )
        is False
    )
    assert (
        record_history_turn(
            hist, "q3", "ATLAS is RUNNING.\n\n[Check: not found: 999]", stamp_live=True, now=now
        )
        is False
    )
    assert hist == []

    clean_reply = "ATLAS is running in Physics mode."
    assert record_history_turn(hist, "Is ATLAS running?", clean_reply, stamp_live=True, now=now) is True
    assert len(hist) == 2
    assert "[Live snapshot at 2026-12-20 10:15:00 CET" in hist[1]["content"]


# ------------------------------------------------------------------ is_archive profile


def test_is_archive_server_transport_stdio_allowlist_and_http(monkeypatch):
    monkeypatch.setenv("PBEAST_URL", "https://pbeast.example/api")
    monkeypatch.setenv("PBEAST_CA_BUNDLE", "/tmp/ca.pem")
    monkeypatch.setenv("TDAQ_SERVER_LOG", "/tmp/log.jsonl")
    monkeypatch.setenv("AIGW_API_KEY", "secret-must-not-leak")

    tr = is_archive.server_transport()
    assert isinstance(tr, StdioTransport)
    assert tr.command == sys.executable
    assert tr.args == ["-m", "tdaq_is_archive.server", "--transport", "stdio"]
    assert tr.env == {
        "PBEAST_URL": "https://pbeast.example/api",
        "PBEAST_CA_BUNDLE": "/tmp/ca.pem",
        "TDAQ_SERVER_LOG": "/tmp/log.jsonl",
    }
    assert "AIGW_API_KEY" not in tr.env

    tr_rc = is_archive.server_transport(profile="run_control")
    assert isinstance(tr_rc, StdioTransport)
    assert tr_rc.args == [
        "-m",
        "tdaq_is_archive.server",
        "--transport",
        "stdio",
        "--profile",
        "run_control",
    ]

    tr_http = is_archive.server_transport(mcp_url="https://tdaq.cern.ch/archive/mcp")
    assert isinstance(tr_http, StreamableHttpTransport)
    assert str(tr_http.url) == "https://tdaq.cern.ch/archive/mcp"


def test_is_archive_env_files_and_load_key_exclude_sibling_is_live(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    real_files = is_archive.env_files()
    assert len(real_files) == 2
    assert real_files[0].name == ".env"
    assert str(real_files[1]).endswith("services/is_archive/.env")
    assert all("is_live" not in f.parts for f in real_files)

    fake_repo = tmp_path / "repo"
    fake_repo.mkdir(parents=True)
    (fake_repo / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")
    (fake_repo / "services" / "is_live").mkdir(parents=True)
    (fake_repo / "services" / "is_archive").mkdir(parents=True)
    (fake_repo / "services" / "is_live" / ".env").write_text("AIGW_API_KEY=from-sibling\n")

    with pytest.raises(MissingApiKeyError, match="AIGW_API_KEY not found"):
        is_archive.load_key(repo_root=fake_repo)

    (fake_repo / "services" / "is_archive" / ".env").write_text("AIGW_API_KEY=from-archive\n")
    assert is_archive.load_key(repo_root=fake_repo) == "from-archive"

    (fake_repo / ".env").write_text("AIGW_API_KEY=from-root\n")
    assert is_archive.load_key(repo_root=fake_repo) == "from-root"


def test_is_archive_policy_prompt_and_timezone_gate(monkeypatch):
    monkeypatch.delenv("TDAQ_GROUNDING", raising=False)
    p = is_archive.build_policy()
    assert p.source == "P-BEAST"
    assert p.ground_with_prior is True
    assert p.grounding == "mark"

    monkeypatch.setenv("TDAQ_GROUNDING", "off")
    assert is_archive.build_policy().grounding == "off"

    assert is_archive.SYSTEM_PROMPT.endswith(is_archive.VOCABULARY)
    assert "webis" not in is_archive.VOCABULARY.lower()
    assert "P-BEAST" in is_archive.VOCABULARY
    assert "Never assume ATLAS" in is_archive.SYSTEM_PROMPT

    fake = FakeAgent("Should not run on Turn 1")
    history: list[dict[str, str]] = []
    q1 = "Was ATLAS running at 08:00 on 20 October 2025?"
    r1 = asyncio.run(is_archive.answer(fake, q1, history=history))
    assert fake.calls == 0
    assert "CERN local time" in r1 and "UTC" in r1
    assert is_archive.record_history_turn(history, q1, r1) is True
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
    r2 = asyncio.run(is_archive.answer(f2, "CERN time", history=history))
    assert f2.calls == 1 and "08:00 CERN time" in r2
    assert f2.seen_messages[0]["content"] == q1
    assert f2.seen_messages[-1]["content"] == "CERN time"
