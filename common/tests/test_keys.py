"""Tests for .env parsing and API key resolution."""

import pytest

from tdaq_common.keys import load_key, parse_env_file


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


def test_load_key_ignores_commented_placeholder(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("# AIGW_API_KEY=sk-commented\nAIGW_API_KEY='sk-active'\n")
    assert load_key(env_file) == "sk-active"


def test_load_key_only_commented_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("AIGW_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("# AIGW_API_KEY=sk-commented\n")
    with pytest.raises(SystemExit):
        load_key(env_file)
