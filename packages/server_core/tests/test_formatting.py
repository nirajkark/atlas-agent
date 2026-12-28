"""Tests for `tdaq_server_core.formatting` and `tdaq_server_core.topology`."""

from __future__ import annotations

from tdaq_server_core import formatting, topology


def test_root_controller_default_and_overrides():
    assert topology.root_controller("initial") == "DefaultRootController"
    assert topology.root_controller("ATLAS") == "RootController"
    assert topology.root_controller("custom", overrides={"custom": "TopRC"}) == "TopRC"
    assert topology.root_controller("initial", overrides={}) == "RootController"


def test_sanitize_text_strips_html_controls_and_truncates():
    raw = "<b>Beam</b><BR/>Dump &amp; test\x00\x07<script>alert(1)</script>"
    clean = formatting.sanitize_text(raw)
    assert "<" not in clean and "\x00" not in clean
    assert clean == "Beam / Dump & testalert(1)"

    long_text = "a" * 500
    truncated = formatting.sanitize_text(long_text, max_len=20)
    assert truncated == "a" * 20 + "... [truncated, 500 chars]"
