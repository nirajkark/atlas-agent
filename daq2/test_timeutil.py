from datetime import datetime, timedelta, timezone

import pytest

import timeutil
from errors import PBeastError


def code(fn, *a, **k):
    with pytest.raises(PBeastError) as e:
        fn(*a, **k)
    return e.value.code


@pytest.mark.parametrize("name", ["CERN", "cern", " Geneva ", "Europe/Zurich"])
def test_cern_aliases(name):
    assert timeutil.zone(name).key == "Europe/Zurich"


@pytest.mark.parametrize("name", ["", "Mars/Base", "../etc/passwd"])
def test_unknown_zone_is_rejected(name):
    assert code(timeutil.zone, name) == "bad_timezone"


def test_offset_time():
    assert timeutil.parse("2025-10-20T08:00+02:00") == datetime(2025, 10, 20, 6, tzinfo=timezone.utc)


def test_zulu_time():
    assert timeutil.parse("2025-10-20T06:00Z") == datetime(2025, 10, 20, 6, tzinfo=timezone.utc)


def test_garbage_time():
    assert code(timeutil.parse, "yesterday") == "bad_time"


def test_naive_time_needs_zone():
    assert code(timeutil.parse, "2025-10-20T08:00") == "timezone_required"


def test_pdf_example_time_is_summer_time():
    # 20 Oct 2025 is still CEST (UTC+2)
    assert timeutil.parse("2025-10-20T08:00", "CERN").hour == 6


def test_winter_time():
    assert timeutil.parse("2025-11-20T08:00", "CERN").hour == 7


def test_repeated_hour_is_rejected():
    assert code(timeutil.parse, "2025-10-26T02:30", "CERN") == "ambiguous_time"


def test_skipped_hour_is_rejected():
    with pytest.raises(PBeastError, match="does not exist"):
        timeutil.parse("2025-03-30T02:30", "CERN")


def test_explicit_offset_resolves_repeated_hour():
    assert timeutil.parse("2025-10-26T02:30+01:00").hour == 1


def test_describe_names_both_zones():
    d = timeutil.describe(datetime(2025, 10, 20, 6, 16, 30, tzinfo=timezone.utc))
    assert d == {"cern_local": "2025-10-20 08:16:30 CEST", "utc": "2025-10-20 06:16:30 UTC"}


def test_describe_winter():
    assert timeutil.describe(datetime(2025, 12, 1, tzinfo=timezone.utc))["cern_local"].endswith("CET")


def test_request_seconds_and_reply_milliseconds():
    t = datetime(2025, 10, 20, 6, tzinfo=timezone.utc)
    assert timeutil.to_seconds(t) == 1760940000
    assert timeutil.from_millis(1760940000250) == t + timedelta(milliseconds=250)


T0 = datetime(2025, 10, 20, 6, tzinfo=timezone.utc)


def test_window_limit_is_inclusive():
    timeutil.check_window(T0, T0 + timedelta(hours=2))
    assert code(timeutil.check_window, T0, T0 + timedelta(hours=2, seconds=1)) == "window_too_large"


def test_reversed_or_empty_window():
    assert code(timeutil.check_window, T0, T0) == "bad_window"


def test_future_window():
    s = timeutil.now() + timedelta(days=1)
    assert code(timeutil.check_window, s, s + timedelta(minutes=5)) == "future_time"


@pytest.mark.parametrize("name", ["EST", "MET", "WET", "CST6CDT"])
def test_abbreviations_are_refused(name):
    assert code(timeutil.zone, name) == "bad_timezone"


def test_cet_in_summer_is_refused():
    # 08:00 CET would be 09:00 on CERN clocks that day; the user may mean either
    assert code(timeutil.parse, "2025-10-20T08:00", "CET") == "ambiguous_time"


def test_right_abbreviations():
    assert timeutil.parse("2025-10-20T08:00", "CEST").hour == 6
    assert timeutil.parse("2025-12-20T08:00", "cet").hour == 7


def test_abbreviation_resolves_the_repeated_hour():
    assert timeutil.parse("2025-10-26T02:30", "CEST").hour == 0
    assert timeutil.parse("2025-10-26T02:30", "CET").hour == 1


def test_date_only_is_not_midnight():
    assert code(timeutil.parse, "2025-10-20", "CERN") == "bad_time"
    assert code(timeutil.parse, "2025-10-20+02:00", "CERN") == "bad_time"
    assert code(timeutil.parse, "2025-10-20-02:00", "CERN") == "bad_time"
    assert code(timeutil.parse, "2025-10-20+00:00", "CERN") == "bad_time"
    # Valid ISO 8601 basic format with time of day is accepted
    assert timeutil.parse("2025-10-20T080000Z").hour == 8


def test_conflicting_zone():
    assert code(timeutil.parse, "2025-10-20T08:00Z", "CERN") == "conflicting_timezone"


def test_secondary_timeutil_edge_cases():
    """ISS-033: offset in tz, post-UTC year bounds, whitespace tz, aware+CET seasonal check."""
    assert timeutil.parse("2025-10-20T08:00", "+02:00").hour == 6
    assert code(timeutil.parse, "2000-01-01T00:30+02:00") == "bad_time"
    assert code(timeutil.parse, "2100-12-31T23:30-02:00") == "bad_time"
    assert code(timeutil.parse, "2025-10-20T08:00", "   ") == "timezone_required"
    assert timeutil.parse("2025-10-20T08:00Z", "   ").hour == 8
    assert code(timeutil.parse, "2025-10-20T08:00+01:00", "CET") == "ambiguous_time"
    assert code(timeutil.to_seconds, datetime(2025, 10, 20, 8, 0)) == "timezone_required"


def test_matching_offset_and_zone():
    assert timeutil.parse("2025-10-20T08:00+02:00", "CERN").hour == 6
    assert timeutil.parse("2025-10-20T06:00Z", "UTC").hour == 6


@pytest.mark.parametrize("text", ["0001-01-01T00:00Z", "1995-01-01T00:00Z", "9999-12-31T23:59Z"])
def test_impossible_years(text):
    assert code(timeutil.parse, text) == "bad_time"


def test_out_of_season_message_gives_the_conversion():
    with pytest.raises(PBeastError, match="08:00 CET is 09:00 on CERN"):
        timeutil.parse("2025-10-20T08:00", "CET")
