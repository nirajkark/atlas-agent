"""CLI wrapper tests for `tdaq_cli.is_live.app`."""

from __future__ import annotations

import pytest

from tdaq_agent.keys import MissingApiKeyError
from tdaq_cli.is_live import app
from tdaq_cli.repl import history_enabled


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


def test_cli_main_turns_missing_api_key_into_clean_exit_1(monkeypatch, capsys):
    async def boom(_argv):
        raise MissingApiKeyError("AIGW_API_KEY not found (test)")

    monkeypatch.setattr(app, "main", boom)
    with pytest.raises(SystemExit) as exc_info:
        app.cli_main([])
    assert exc_info.value.code == 1
    assert "AIGW_API_KEY not found (test)" in capsys.readouterr().err
