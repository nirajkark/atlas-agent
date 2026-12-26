"""Tests for `tdaq_runtime.guardrails.freshness`: telemetry claims and live-snapshot stamping."""

from __future__ import annotations

from datetime import UTC, datetime

from tdaq_runtime.guardrails import freshness


def test_has_telemetry_claim_catches_live_followups_and_allows_non_telemetry():
    claims = [
        "ATLAS's still RUNNING.",
        "It's currently CONFIGURED.",
        "ATLAS isn't running.",
        "ATLAS remains in INITIAL.",
        "ATLAS stayed in `HLTSTOPPED`.",
        "ATLAS is **RUNNING**.",
        "ATLAS is no longer running.",
        "ATLAS is already STOPPED.",
        "ATLAS is in ROIBSTOPPED.",
        "ATLAS is DCSTOPPED.",
        "ATLAS is SFOSTOPPED.",
        "ATLAS is GTHSTOPPED.",
        "ATLAS is ABSENT.",
        "ATLAS is in a fault state.",
        "ATLAS is in error state.",
        "ATLAS is in fault.",
        "Controller shows fault=false and busy=true.",
        "There are no faults reported.",
        "ATLAS has faults right now.",
        "Currently at lumiblock #42.",
        "Run #497727 is active.",
        "Recorded 12,345 events.",
        "Rate is 1.8 kHz and 500 MB/s at 6800 GeV.",
    ]
    for text in claims:
        assert freshness.has_telemetry_claim(text) is True, f"missed claim: {text!r}"

    non_claims = [
        "Hello! How can I help you?",
        "I am read-only and cannot restart anything.",
        "Which partition would you like me to check?",
        "I can inspect partitions, IS servers, and Run Control states.",
        "Start time is required.",
        "Please specify whether that time is in CERN local time (Europe/Zurich) or UTC.",
    ]
    for text in non_claims:
        assert freshness.has_telemetry_claim(text) is False, f"false positive: {text!r}"


def test_stamp_live_snapshot_formats_cern_local_time():
    now = datetime(2026, 12, 20, 9, 15, 0, tzinfo=UTC)
    stamped = freshness.stamp_live_snapshot("ATLAS is RUNNING.", now=now)
    assert stamped == (
        "ATLAS is RUNNING.\n\n"
        "[Live snapshot at 2026-12-20 10:15:00 CET — call a tool to re-check current status]"
    )

    summer = datetime(2025, 5, 15, 3, 55, 0, tzinfo=UTC)
    stamped_summer = freshness.stamp_live_snapshot("ATLAS is RUNNING.", now=summer)
    assert "[Live snapshot at 2025-05-15 05:55:00 CEST" in stamped_summer

    default_stamped = freshness.stamp_live_snapshot("OK")
    assert default_stamped.startswith("OK\n\n[Live snapshot at ")
    assert freshness.strip_live_snapshot(stamped) == "ATLAS is RUNNING."
    assert freshness.strip_live_snapshot("ATLAS is RUNNING.") == "ATLAS is RUNNING."
