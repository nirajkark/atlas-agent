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
