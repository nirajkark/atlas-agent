"""Tests for `tdaq_runtime.core.formatting`: timestamps, text sanitization, and root controller."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tdaq_runtime.core import formatting


def test_root_controller_default_and_overrides():
    assert formatting.root_controller("initial") == "DefaultRootController"
    assert formatting.root_controller("ATLAS") == "RootController"
    assert formatting.root_controller("custom", overrides={"custom": "TopRC"}) == "TopRC"
    assert formatting.root_controller("initial", overrides={}) == "RootController"


def test_describe_names_both_zones_and_rejects_naive_datetime():
    summer = formatting.describe(datetime(2025, 5, 15, 3, 55, tzinfo=UTC))
    assert summer == {
        "cern_local": "2025-05-15 05:55:00 CEST",
        "utc": "2025-05-15 03:55:00 UTC",
    }

    winter = formatting.describe(datetime(2026, 12, 20, 9, 15, tzinfo=UTC))
    assert winter == {
        "cern_local": "2026-12-20 10:15:00 CET",
        "utc": "2026-12-20 09:15:00 UTC",
    }

    with pytest.raises(ValueError, match="timezone-aware"):
        formatting.describe(datetime(2025, 5, 15, 3, 55))


def test_sanitize_text_strips_html_controls_and_truncates():
    raw = "<b>Beam</b><BR/>Dump &amp; test\x00\x07<script>alert(1)</script>"
    clean = formatting.sanitize_text(raw)
    assert "<" not in clean and "\x00" not in clean
    assert clean == "Beam / Dump & testalert(1)"

    long_text = "a" * 500
    truncated = formatting.sanitize_text(long_text, max_len=20)
    assert truncated == "a" * 20 + "... [truncated, 500 chars]"
