"""Tests for `tdaq_runtime.guardrails.grounding` (Typed Grounding v2)."""

from __future__ import annotations

import json

from tdaq_runtime.guardrails.grounding import GroundingSources, sources_of, ungrounded

TOOL = {
    "time": {"cern_local": "2025-05-15 05:55:00 CEST", "utc": "2025-05-15 03:55:00 UTC"},
    "published_before": {
        "cern_local": "2025-05-15 01:24:05 CEST",
        "utc": "2025-05-14 23:24:05 UTC",
    },
    "value": 92345.6,
    "dead_time": 0.018,
    "seconds": 942.0,
    "run_number": 497727,
}
SRC = sources_of("Was ATLAS running at 05:55 CERN time on 15 May 2025?", [TOOL])


def bad(answer: str) -> list[str]:
    return ungrounded(answer, SRC)


def test_copied_values_are_grounded():
    assert bad("Run 497727 was active at 05:55 CEST (03:55:00 UTC) on 2025-05-15.") == []


def test_wrong_zone_label_is_caught():
    assert bad("It was published before 01:24 CET.") == ["01:24 CET"]
    assert bad("Published before 01:24:05 UTC.") == ["01:24:05 UTC"]


def test_invented_values_are_caught():
    assert bad("The run number was 497728 and it started at 04:12.") == ["04:12", "497728"]


def test_rounding_and_units_are_allowed():
    assert bad("The rate was about 92 kHz (92,346 Hz), dead time 1.8 %, 15.7 min.") == []


def test_small_numbers_and_list_marks_are_ignored():
    assert bad("1. The window is at most 2 hours.\n2. Ask again.") == []


def test_typography_of_the_model():
    assert bad("Run **497\u202f727** at 05:55\u202fCEST") == []


def test_duration_written_as_clock():
    assert bad("It took 00:15:42.") == []


def test_grounding_catches_false_negatives_and_avoids_url_pollution():
    simple = sources_of(
        "Is ATLAS running?",
        [
            {
                "available": True,
                "state": "RUNNING",
                "source": "http://127.0.0.1:8080/info/current/ATLAS",
                "time": {
                    "cern_local": "2025-10-20 08:00:00 CEST",
                    "utc": "2025-10-20 06:00:00 UTC",
                },
            }
        ],
    )
    assert ungrounded("ATLAS recorded 100000 events.", simple) == ["100000"]
    assert ungrounded("Trigger rate is 8080 Hz.", simple) == ["8080"]
    assert ungrounded("Rate is 127 kHz.", simple) == ["127"]
    assert ungrounded("Rate was -99999 Hz.", simple) == ["-99999"]
    assert ungrounded("Rate was 99999Hz and latency 500ms.", simple) == ["99999", "500"]
    assert ungrounded("Flux was 1.5e9.", simple) == ["1.5e9"]
    assert ungrounded("Occurred on 2029-12-31.", simple) == ["2029-12-31"]
    assert ungrounded("Range 100-99999 and ratio 100/99999.", simple) == [
        "100",
        "99999",
        "100",
        "99999",
    ]


def test_grounding_sign_preservation_and_iso_offsets():
    assert bad("Rate was -92345.6 Hz.") == ["-92345.6"]
    iso_src = sources_of("", [{"time": "2025-10-20T08:00:00+02:00"}])
    assert ungrounded("At 2025-10-20T08:00:00+02:00.", iso_src) == []
    assert "345" in ungrounded("Blocks 12 345.", sources_of("", [{"blocks": 12345}]))


def test_prose_compound_durations_verified_by_total_seconds():
    src = sources_of("Is it taking data?", [{"active_time": {"seconds": 258040, "hhmmss": "71:40:40"}}])
    assert ungrounded("Active time 71\u202fh\u202f40\u202fm\u202f40\u202fs.", src) == []
    assert ungrounded("Active time 71 hours 40 minutes.", src) == []
    assert ungrounded("Active time 71 h 45 m 0 s.", src) == ["71 h 45 m 0 s"]
    assert ungrounded("There were 71 controllers.", src) == ["71"]
    assert bad("It took 15 min 42 sec.") == []
    assert bad("It took 15 min 59 sec.") == ["15 min 59 sec"]


def test_spaced_dmy_date_before_clock_time_is_grounded_and_fabricated_caught():
    src = sources_of(
        "status of initial?",
        [
            {
                "is_updated": "15/12/26 07:58:05.351823",
                "is_updated_time": {
                    "cern_local": "2026-12-15 07:58:05 CET",
                    "utc": "2026-12-15 06:58:05 UTC",
                },
            }
        ],
    )
    assert ungrounded("Current as of **15\u202f12\u202f26\u202f07:58:05\u202fCET**.", src) == []
    assert ungrounded("Current as of 15 12 29 07:58:05 CET.", src) == ["15 12 29"]
    assert ungrounded("Ready\u20114\u2011Physics is not published.", src) == []


def test_table_row_numbers_are_not_checked_but_real_first_columns_are():
    src = sources_of("last transitions", [{"run_number": 497727}])
    rows = "\n".join(f"| {i} | 2026-07-03 11:45:28 CEST | STOP |" for i in range(1, 11))
    table = "| # | Time | Transition |\n|---|---|---|\n" + rows
    assert not [x for x in ungrounded(table, src) if x.isdigit() and int(x) <= 10]
    runs = "| Run | Type |\n|---|---|\n| 497727 | Physics |\n| 497999 | Physics |"
    assert ungrounded(runs, src) == ["497999"]


def test_bounded_rounding_tolerance_catches_1000_against_1400():
    src = sources_of("What is the trigger rate?", [{"rate": 1400}])
    assert ungrounded("The rate was 1000 Hz.", src) == ["1000"]
    assert ungrounded("The rate was 1400 Hz.", src) == []

    rate_src = sources_of("What is the rate?", [{"value": 92345.6}])
    assert ungrounded("The rate was 92 kHz (92,346 Hz).", rate_src) == []
    assert ungrounded("The rate was about 92,300 Hz.", rate_src) == []
    assert ungrounded("The rate was about 90,000 Hz.", rate_src) == ["90,000"]


def test_exact_ids_are_never_scaled_or_rounded():
    src = sources_of(
        "What happened in run 512345?",
        [{"run_number": 512345, "lumiblock": 412000, "pid": 88400}],
    )
    assert isinstance(src, GroundingSources)
    assert src.exact_ids == {512345, 412000, 88400}
    assert ungrounded("Run 512345 at lumiblock 412000 (PID 88400).", src) == []
    assert ungrounded("Run 512 was active.", src) == ["512"]
    assert ungrounded("Run 512000 was active.", src) == ["512000"]
    assert ungrounded("We were at lumiblock 412.", src) == ["412"]
    assert ungrounded("Process PID 88.", src) == ["88"]

    nested = sources_of(
        "Lumi block?",
        [
            {
                "run_number": {"available": True, "value": 512345},
                "lumiblock": {"available": True, "value": 412000},
            }
        ],
    )
    assert nested.exact_ids == {512345, 412000}
    assert ungrounded("Run 512 at lumiblock 412.", nested) == ["512", "412"]
    assert ungrounded("Run 512345 at lumiblock 412000.", nested) == []


def test_non_telemetry_prose_and_note_keys_do_not_validate_numbers():
    src = sources_of(
        "Show the last 200 transitions",
        [
            {
                "available": False,
                "reason": "bad_argument",
                "detail": "last_n must be between 1 and 100",
                "header": "ATLAS - RUNNING (Run 888888)",
                "summary": "Reached 75000 Hz at 14:30 CEST",
                "mode_note": "Fallback window is 3600 seconds",
                "command_sender_note": "Max retries is 42",
            }
        ],
    )
    assert ungrounded("Up to 100 transitions are supported.", src) == ["100"]
    assert ungrounded("Run 888888 was active.", src) == ["888888"]
    assert ungrounded("Rate hit 75000 Hz at 14:30 CEST.", src) == ["14:30 CEST", "75000"]
    assert ungrounded("Window is 3600 seconds.", src) == ["3600"]
    assert ungrounded("Max retries is 42.", src) == ["42"]
    assert src.states == set()


def test_flipped_state_claims_are_caught_while_negations_pass():
    src = sources_of(
        "Is ATLAS running?",
        [json.dumps({"available": True, "state": "CONNECTED", "running": False})],
    )
    assert "state=RUNNING" in ungrounded("ATLAS is RUNNING.", src)
    assert "state=RUNNING" in ungrounded("ATLAS is currently running.", src)
    assert "state=RUNNING" in ungrounded("State: RUNNING.", src)
    assert "state=CONFIGURED" in ungrounded("ATLAS is in the CONFIGURED state.", src)

    assert ungrounded("ATLAS is not running (CONNECTED).", src) == []
    assert ungrounded("ATLAS is not in RUNNING state; state is CONNECTED.", src) == []
    assert ungrounded("ATLAS is no longer RUNNING and is currently CONNECTED.", src) == []
    assert ungrounded("The partition is initial and state is CONNECTED.", src) == []

    down_src = sources_of("Is FOO running?", [{"available": True, "state": None, "running": False}])
    assert "state=RUNNING" in ungrounded("FOO is running.", down_src)
    assert ungrounded("FOO is not running.", down_src) == []

    trans_src = sources_of(
        "Last transition?",
        [{"transitions": [{"from_state": "CONFIGURED", "to_state": "RUNNING"}]}],
    )
    assert trans_src.states == {"CONFIGURED", "RUNNING"}
    assert ungrounded("ATLAS transitioned from CONFIGURED and is RUNNING.", trans_src) == []
    assert "state=INITIAL" in ungrounded("ATLAS is INITIAL.", trans_src)


def test_flipped_boolean_claims_are_caught_and_mixed_booleans_do_not_false_positive():
    fault_true = sources_of(
        "Any faults?", [{"fault": True, "busy": True, "recording_enabled": True}]
    )
    assert "fault=false" in ungrounded("There are no faults.", fault_true)
    assert "fault=false" in ungrounded("The controller is not in fault.", fault_true)
    assert "fault=false" in ungrounded("fault: false", fault_true)
    assert "busy=false" in ungrounded("The controller is not busy.", fault_true)
    assert "recording_enabled=false" in ungrounded("Recording is disabled.", fault_true)
    assert (
        ungrounded(
            "The controller is in a fault state, is busy, and recording is enabled.", fault_true
        )
        == []
    )

    fault_false = sources_of(
        "Any faults?", [{"fault": False, "busy": False, "recording_enabled": False}]
    )
    assert "fault=true" in ungrounded("The controller is in a fault state.", fault_false)
    assert "fault=true" in ungrounded("fault=true", fault_false)
    assert "fault=true" in ungrounded("ATLAS has a fault.", fault_false)
    assert "busy=true" in ungrounded("The controller is busy.", fault_false)
    assert "recording_enabled=true" in ungrounded("Recording is enabled.", fault_false)
    assert (
        ungrounded(
            "There are no faults, not in a fault state, not busy, recording is disabled.",
            fault_false,
        )
        == []
    )

    mixed = sources_of(
        "Controller health?",
        [{"rows": [{"fault": True, "busy": False}, {"fault": False, "busy": True}]}],
    )
    assert mixed.booleans["fault"] == {True, False}
    assert (
        ungrounded("One controller is in a fault state while another has no faults.", mixed) == []
    )


def test_prior_tool_results_scopes_archive_followups():
    turn1 = json.dumps({
        "available": True,
        "state": "RUNNING",
        "run_number": 512345,
        "value": 92345.6,
        "time": {"cern_local": "2025-10-20 08:00:00 CEST", "utc": "2025-10-20 06:00:00 UTC"},
    })
    answer = "In Run 512345 at 08:00 CEST, ATLAS was RUNNING at 92 kHz."

    with_prior = sources_of("Repeat that in kHz", [], prior_tool_results=[turn1])
    assert ungrounded(answer, with_prior) == []

    without_prior = sources_of("Repeat that in kHz", [])
    bad_without = ungrounded(answer, without_prior)
    assert "08:00 CEST" in bad_without
    assert "512345" in bad_without
    assert "92" in bad_without


def test_ungrounded_accepts_legacy_raw_string_sources():
    assert ungrounded("Rate was 1400 Hz.", "rate 1400") == []
    assert ungrounded("Rate was 1000 Hz.", "rate 1400") == ["1000"]


def test_a_time_range_with_a_dash_reads_both_times():
    """Live answer: '10:15:54–10:15:58 CEST' flagged '15:58 CEST' although 10:15:58 was in data."""
    src = '["2025-08-13 10:15:54 CEST", "2025-08-13 10:15:58 CEST"]'
    assert ungrounded("around 10:15:54\u201310:15:58 CEST", src) == []
    assert ungrounded("around 10:15:54-10:15:58 CEST", src) == []
    assert ungrounded("around 10:15:54\u201310:16:30 CEST", src) == ["10:16:30 CEST"]


def test_http_status_in_error_payload_is_grounded_as_exact_id():
    src = sources_of(
        "Is P-BEAST healthy?",
        [{"available": False, "reason": "unavailable", "http_status": 503, "detail": "503 Service Unavailable"}],
    )
    assert 503 in src.exact_ids
    assert ungrounded("P-BEAST returned 503 Service Unavailable.", src) == []
    assert ungrounded("P-BEAST returned 504 Gateway Timeout.", src) == ["504"]
