"""Tests for `tdaq_agent.keys`: `.env` parsing and root->service key resolution."""

from __future__ import annotations

import pytest

from tdaq_agent.keys import MissingApiKeyError, default_env_files, load_key, parse_env_file


def test_parse_env_ignores_comments_and_strips_quotes():
    raw = """
    # AIGW_API_KEY=sk-commented-out
    # comment with = sign
    EMPTY_VAL=
    export AIGW_API_KEY="sk-real-key-123"
    SINGLE='hello world'
    """
    env = parse_env_file(raw)
    assert env["AIGW_API_KEY"] == "sk-real-key-123"
    assert env["SINGLE"] == "hello world"
    assert env["EMPTY_VAL"] == ""


def test_load_key_env_precedence_and_commented_placeholder(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("# AIGW_API_KEY=sk-commented\nAIGW_API_KEY='sk-active'\n")

    monkeypatch.setenv("AIGW_API_KEY", "sk-from-env")
    assert load_key(env_file) == "sk-from-env"

    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    assert load_key(env_file) == "sk-active"


def test_load_key_only_commented_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("# AIGW_API_KEY=sk-commented\n")
    with pytest.raises(MissingApiKeyError, match="AIGW_API_KEY not found") as exc_info:
        load_key(env_file)
    assert isinstance(exc_info.value, RuntimeError)
    assert not isinstance(exc_info.value, SystemExit)


def test_default_env_files_checks_repo_root_then_service_dir_never_sibling(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    (tmp_path / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")
    svc_a = tmp_path / "services" / "is_live"
    svc_b = tmp_path / "services" / "is_archive"
    svc_a.mkdir(parents=True)
    svc_b.mkdir(parents=True)

    # Sibling `.env` must never be included or read
    (svc_b / ".env").write_text("AIGW_API_KEY=sk-sibling-secret\n")

    files = default_env_files(service_dir=svc_a)
    assert files == (tmp_path / ".env", svc_a / ".env")

    with pytest.raises(MissingApiKeyError):
        load_key(service_dir=svc_a)

    (svc_a / ".env").write_text("AIGW_API_KEY=sk-service-a\n")
    assert load_key(service_dir=svc_a) == "sk-service-a"

    # Repo root `.env` takes precedence over service_dir `.env`
    (tmp_path / ".env").write_text("AIGW_API_KEY=sk-repo-root\n")
    assert load_key(service_dir=svc_a) == "sk-repo-root"
