"""Tests for `tdaq_runtime.core.config`: lazy env helpers, URL validation, and credential redaction."""

from __future__ import annotations

import pytest

from tdaq_runtime.core import config


def test_env_str_reads_lazily_and_handles_blank(monkeypatch):
    monkeypatch.delenv("TEST_TDAQ_STR", raising=False)
    assert config.env_str("TEST_TDAQ_STR", "fallback") == "fallback"

    monkeypatch.setenv("TEST_TDAQ_STR", "   ")
    assert config.env_str("TEST_TDAQ_STR", "fallback") == "fallback"

    monkeypatch.setenv("TEST_TDAQ_STR", "  Europe/Zurich  ")
    assert config.env_str("TEST_TDAQ_STR", "fallback") == "Europe/Zurich"


def test_env_float_parses_and_enforces_bounds(monkeypatch):
    monkeypatch.delenv("TEST_TDAQ_FLOAT", raising=False)
    assert config.env_float("TEST_TDAQ_FLOAT", 15.0) == 15.0

    monkeypatch.setenv("TEST_TDAQ_FLOAT", "22.5")
    assert config.env_float("TEST_TDAQ_FLOAT", 15.0, min_value=1.0, max_value=60.0) == 22.5

    monkeypatch.setenv("TEST_TDAQ_FLOAT", "not-a-float")
    with pytest.raises(ValueError, match="must be a number"):
        config.env_float("TEST_TDAQ_FLOAT", 15.0)

    monkeypatch.setenv("TEST_TDAQ_FLOAT", "nan")
    with pytest.raises(ValueError, match="must be finite"):
        config.env_float("TEST_TDAQ_FLOAT", 15.0)

    monkeypatch.setenv("TEST_TDAQ_FLOAT", "0.1")
    with pytest.raises(ValueError, match="below minimum"):
        config.env_float("TEST_TDAQ_FLOAT", 15.0, min_value=1.0)

    monkeypatch.setenv("TEST_TDAQ_FLOAT", "120.0")
    with pytest.raises(ValueError, match="exceeds maximum"):
        config.env_float("TEST_TDAQ_FLOAT", 15.0, max_value=60.0)


def test_redact_url_userinfo_strips_credentials_and_preserves_rest():
    assert (
        config.redact_url_userinfo("https://alice:s3cr3t@pbeast.cern.ch:8443/api?x=1#top")
        == "https://pbeast.cern.ch:8443/api?x=1#top"
    )
    assert config.redact_url_userinfo("http://token@127.0.0.1:8080/info") == "http://127.0.0.1:8080/info"
    assert config.redact_url_userinfo("https://user:p@ss@host:8443/x") == "https://host:8443/x"
    assert config.redact_url_userinfo("http://u:p@[::1]:8080/info") == "http://[::1]:8080/info"
    # '@' in query string is not userinfo and must be preserved
    no_creds = "https://pbeast.cern.ch/query?owner=alice@cern.ch"
    assert config.redact_url_userinfo(no_creds) == no_creds
    assert config.redact_url_userinfo("") == ""


def test_validate_http_url_checks_scheme_host_and_redacts_errors():
    assert config.validate_http_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert config.validate_http_url("  https://pbeast.cern.ch/tdaq  ") == "https://pbeast.cern.ch/tdaq"

    with pytest.raises(ValueError, match="Unsupported URL scheme"):
        config.validate_http_url("http://127.0.0.1:8080", allow_http=False)

    with pytest.raises(ValueError, match="Unsupported URL scheme"):
        config.validate_http_url("https://pbeast.cern.ch", allow_https=False)

    with pytest.raises(ValueError, match="Unsupported URL scheme") as exc_info:
        config.validate_http_url("ftp://alice:supersecret@host.example/file")
    assert "supersecret" not in str(exc_info.value)

    for bad in ("", "   ", "http:///missing-host", "https://host:999999/badport", "http://bad host/x"):
        with pytest.raises(ValueError):
            config.validate_http_url(bad)
