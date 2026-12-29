"""Tests for shared HTTP(S) URL validation and credential redaction in `tdaq_contracts.urls`."""

from __future__ import annotations

import pytest

from tdaq_contracts import redact_url_userinfo, validate_http_url


def test_redact_url_userinfo_strips_credentials():
    assert (
        redact_url_userinfo("https://alice:s3cr3t@pbeast.cern.ch:8443/api?x=1#top")
        == "https://pbeast.cern.ch:8443/api?x=1#top"
    )
    assert redact_url_userinfo("http://127.0.0.1:8080/info") == "http://127.0.0.1:8080/info"
    assert redact_url_userinfo("") == ""


def test_validate_http_url_accepts_http_and_https_and_rejects_bad_urls():
    assert validate_http_url("  http://127.0.0.1:8080  ") == "http://127.0.0.1:8080"
    assert validate_http_url("https://pbeast.cern.ch/api") == "https://pbeast.cern.ch/api"

    with pytest.raises(ValueError, match="Unsupported URL scheme") as exc_info:
        validate_http_url("ftp://user:supersecret@host.example/file")
    assert "supersecret" not in str(exc_info.value)

    for bad in ("", "   ", "http://", "http://bad host/x", "http://host:99999"):
        with pytest.raises(ValueError):
            validate_http_url(bad)
