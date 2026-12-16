"""Grounding check. The zone slips below were made by gpt-oss-20b in the Stage 1 baseline."""

from tdaq_common.grounding import sources_of, ungrounded

TOOL = {"time": {"cern_local": "2025-05-15 05:55:00 CEST", "utc": "2025-05-15 03:55:00 UTC"},
        "published_before": {"cern_local": "2025-05-15 01:24:05 CEST",
                             "utc": "2025-05-14 23:24:05 UTC"},
        "value": 92345.6, "dead_time": 0.018, "seconds": 942.0, "run_number": 497727}
SRC = sources_of("Was ATLAS running at 05:55 CERN time on 15 May 2025?", [TOOL])


def bad(answer):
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
    assert bad("Run **497 727** at 05:55 CEST") == []


def test_duration_written_as_clock():
    assert bad("It took 00:15:42.") == []


def test_wrong_zone_label_on_a_copied_time_is_repaired():
    from tdaq_common.grounding import repair_zones
    text, fixed = repair_zones("Published before **01:24:05 CET**.", SRC)
    assert text == "Published before **01:24:05 CEST**." and fixed == ["01:24:05 CET -> CEST"]
    assert bad(text) == []


def test_repair_leaves_converted_times_alone():
    from tdaq_common.grounding import repair_zones
    text, fixed = repair_zones("It was 04:24 UTC.", SRC)       # not in the sources at all
    assert fixed == [] and bad(text) == ["04:24 UTC"]


def test_repair_needs_a_single_zone():
    from tdaq_common.grounding import repair_zones
    src = sources_of("", [{"a": "08:00:00 CEST", "b": "08:00:00 UTC"}])
    assert repair_zones("at 08:00 CET", src) == ("at 08:00 CET", [])


def test_grounding_catches_false_negatives_and_avoids_url_pollution():
    """ISS-009: fabricated dates, negative/attached units, sci notation, URL digits must fail."""
    simple = sources_of(
        "Is ATLAS running?",
        [{"available": True, "state": "RUNNING", "source": "http://127.0.0.1:8080/info/current/ATLAS",
          "time": {"cern_local": "2025-10-20 08:00:00 CEST", "utc": "2025-10-20 06:00:00 UTC"}}],
    )
    assert ungrounded("ATLAS recorded 100000 events.", simple) == ["100000"]
    assert ungrounded("Trigger rate is 8080 Hz.", simple) == ["8080"]
    assert ungrounded("Rate is 127 kHz.", simple) == ["127"]
    assert ungrounded("Rate was -99999 Hz.", simple) == ["-99999"]
    assert ungrounded("Rate was 99999Hz and latency 500ms.", simple) == ["99999", "500"]
    assert ungrounded("Flux was 1.5e9.", simple) == ["1.5e9"]
    assert ungrounded("Occurred on 2029-12-31.", simple) == ["2029-12-31"]
    assert ungrounded("Range 100-99999 and ratio 100/99999.", simple) == ["100", "99999", "100", "99999"]


def test_grounding_sign_preservation_iso_offsets_and_markdown_zone_repair():
    """ISS-009: sign flips caught; ISO +01:00 not flagged; markdown-wrapped zone repaired."""
    from tdaq_common.grounding import repair_zones
    assert bad("Rate was -92345.6 Hz.") == ["-92345.6"]
    iso_src = sources_of("", [{"time": "2025-10-20T08:00:00+02:00"}])
    assert ungrounded("At 2025-10-20T08:00:00+02:00.", iso_src) == []
    fixed_text, fixed = repair_zones("Published at **01:24:05** **CET**.", SRC)
    assert fixed_text == "Published at **01:24:05** **CEST**." and len(fixed) == 1
    assert "345" in ungrounded("Blocks 12 345.", sources_of("", [{"blocks": 12345}]))


def test_prose_compound_durations_verified_by_total_seconds():
    """ISS-042: '71 h 40 m 40 s' matches seconds=258040 / hhmmss='71:40:40'; fabricated fails."""
    src = sources_of("Is it taking data?", [{"active_time": {"seconds": 258040, "hhmmss": "71:40:40"}}])
    assert ungrounded("Active time 71\u202fh\u202f40\u202fm\u202f40\u202fs.", src) == []
    assert ungrounded("Active time 71 hours 40 minutes.", src) == []
    assert ungrounded("Active time 71 h 45 m 0 s.", src) == ["71 h 45 m 0 s"]
    assert ungrounded("There were 71 controllers.", src) == ["71"]
    assert bad("It took 15 min 42 sec.") == []
    assert bad("It took 15 min 59 sec.") == ["15 min 59 sec"]


def test_spaced_dmy_date_before_clock_time_is_grounded_and_fabricated_caught():
    src = sources_of("status of initial?", [{
        "is_updated": "15/12/26 07:58:05.351823",
        "is_updated_time": {"cern_local": "2026-12-15 07:58:05 CET", "utc": "2026-12-15 06:58:05 UTC"},
    }])
    assert ungrounded("Current as of **15\u202f12\u202f26\u202f07:58:05\u202fCET**.", src) == []
    assert ungrounded("Current as of 15 12 29 07:58:05 CET.", src) == ["15 12 29"]
    assert ungrounded("Ready\u20114\u2011Physics is not published.", src) == []


def test_table_row_numbers_are_not_checked_but_real_first_columns_are():
    """Live DAQ-2 run: a 10-row transitions table had its row numbers 3..9 flagged."""
    src = sources_of("last transitions", [{"run_number": 497727}])
    rows = "\n".join(f"| {i} | 2026-07-03 11:45:28 CEST | STOP |" for i in range(1, 11))
    table = "| # | Time | Transition |\n|---|---|---|\n" + rows
    assert not [x for x in ungrounded(table, src) if x.isdigit() and int(x) <= 10]
    # A first column that is not 1, 2, 3 ... holds data and stays checked.
    runs = "| Run | Type |\n|---|---|\n| 497727 | Physics |\n| 497999 | Physics |"
    assert ungrounded(runs, src) == ["497999"]
