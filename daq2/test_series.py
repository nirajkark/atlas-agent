from datetime import datetime, timedelta, timezone

import pytest

import series
from errors import PBeastError

T0 = datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc)     # 08:00 CEST
MS0 = 1760940000000


def reply(*pts):
    """pts: (seconds after T0, value)"""
    return [{"label": "o", "tags": {}, "datapoints": [[MS0 + int(s * 1000), v] for s, v in pts]}]


def at(s):
    return T0 + timedelta(seconds=s)


def test_points_are_milliseconds():
    assert series.points(reply((0, "A")))[0].time == T0


def test_no_series_is_empty():
    assert series.points([]) == []


def test_several_series_are_refused():
    with pytest.raises(PBeastError, match="expected one series"):
        series.points(reply((0, 1)) + reply((0, 2)))


def test_malformed_points():
    with pytest.raises(PBeastError) as e:
        series.points([{"datapoints": [[1]]}])
    assert e.value.code == "bad_response"


def segs(*pts):
    return series.segments(series.points(reply(*pts)))


def test_equal_values_merge():
    s = segs((0, "A"), (10, "A"), (20, "B"))
    assert [(x.value, x.start, x.end) for x in s] == [("A", at(0), at(10)), ("B", at(20), at(20))]


def test_return_to_a_value_is_a_new_segment():
    assert [x.value for x in segs((0, "A"), (1, "B"), (2, "A"))] == ["A", "B", "A"]


def test_null_separates_equal_values():
    # RUNNING, object removed, RUNNING again: the middle is unknown, not RUNNING
    s = segs((0, "RUNNING"), (10, "RUNNING"), (20, None), (30, "RUNNING"))
    assert [x.value for x in s] == ["RUNNING", None, "RUNNING"]


def test_false_and_zero_are_values_not_gaps():
    assert [x.value for x in segs((0, 0), (1, None), (2, False))] == [0, None, False]


def test_true_is_not_one():
    assert [x.value for x in segs((0, 1), (1, True))] == [1, True]


def test_value_inside_a_segment():
    a = series.value_at(segs((0, "A"), (100, "A")), at(50))
    assert a.known and a.value == "A"


def test_value_changes_at_the_first_publication():
    s = segs((0, "A"), (10, "A"), (20, "B"))
    assert series.value_at(s, at(19)).value == "A"
    assert series.value_at(s, at(20)).value == "B"


def test_nothing_before_is_unknown():
    assert series.value_at(segs((10, "A")), at(0)).known is False


def test_unknown_after_end_of_validity():
    a = series.value_at(segs((0, "RUNNING"), (10, "RUNNING"), (20, None)), at(30))
    assert a.known is False and "not published" in a.reason


def test_recent_value_still_counts():
    assert series.value_at(segs((0, "A")), at(299)).known


def test_stale_value_is_unknown():
    a = series.value_at(segs((0, "RUNNING")), at(301))
    assert a.known is False and a.value is None and a.seen == at(0)


def test_changes():
    s = segs((0, "CONNECTED"), (990, "RUNNING"))
    assert series.changes(s, at(0), at(2000)) == [(at(990), "CONNECTED", "RUNNING")]


def test_changes_outside_the_window_are_left_out():
    assert series.changes(segs((0, "A"), (10, "B")), at(11), at(20)) == []


def test_first_value_is_not_a_change():
    # what came before the first point is unknown, so it is not reported as a transition
    assert series.changes(segs((0, "RUNNING"), (5, "RUNNING")), at(0), at(10)) == []


def test_pdf_example_entry_time():
    s = segs((-100, "CONNECTED"), (900, "CONNECTED"), (990, "RUNNING"))
    assert series.next_entry(s, at(0), "RUNNING") == at(990)      # 08:16:30 CEST


def test_no_entry():
    assert series.next_entry(segs((0, "A"), (9, "B")), at(0), "RUNNING") is None


def test_durations():
    s = segs((0, "A"), (60, "A"), (60.5, "B"), (120, "B"))
    assert series.durations(s, at(0), at(120)) == {"A": 60.5, "B": 59.5}


def test_unpublished_time_is_unknown_not_a_state():
    s = segs((0, "RUNNING"), (60, "RUNNING"), (70, None), (100, "RUNNING"), (120, "RUNNING"))
    assert series.durations(s, at(0), at(120)) == {"RUNNING": 90.0, "unknown": 30.0}


def test_no_data_is_all_unknown():
    assert series.durations([], at(0), at(60)) == {"unknown": 60.0}


def test_stale_tail_is_unknown():
    assert series.durations(segs((0, "A")), at(0), at(600)) == {"A": 300.0, "unknown": 300.0}


def test_whole_second_times_suggest_downsampling():
    assert series.maybe_downsampled(series.points(reply(*((i, i) for i in range(200)))))
    assert not series.maybe_downsampled(series.points(reply(*((i + .25, i) for i in range(200)))))
    assert not series.maybe_downsampled(series.points(reply((0, 1), (1, 2))))


# Real reply for ATLAS.RCStateInfo.state.RunCtrl.RootController, 2025-10-20 07:45-09:00 CEST.
# Held values reach beyond the window on both sides.
REAL = [{"label": "RunCtrl.RootController", "isString": True, "datapoints": [
    [1760917515946, "NONE"], [1760940554573, "NONE"], [1760940582061, "INITIAL"],
    [1760940585070, "INITIAL"], [1760940807810, "CONFIGURED"], [1760940807824, "CONFIGURED"],
    [1760940887486, "CONNECTED"], [1760940987493, "CONNECTED"], [1760940988511, "RUNNING"],
    [1760983790298, "RUNNING"]]}]


def test_real_archive_reply():
    s = series.segments(series.points(REAL))
    assert series.value_at(s, at(0)).value == "NONE"
    entered = series.next_entry(s, at(0), "RUNNING")
    assert (entered - T0).total_seconds() == 988.511              # 08:16:28.511 CEST
    d = series.durations(s, at(0), at(3600))
    assert d["RUNNING"] == pytest.approx(2611.489) and "unknown" not in d


def test_statistics_are_weighted_by_time():
    s = series.statistics(segs((0, 10), (90, 10), (90.5, 110), (100, 110)), at(0), at(100))
    assert (s["min"], s["max"]) == (10, 110) and s["mean"] == pytest.approx(19.5)


def test_statistics_do_not_count_gaps_as_zero():
    s = series.statistics(segs((0, 50), (60, None), (90, 50), (100, 50)), at(0), at(100))
    assert s["mean"] == 50 and s["unknown_seconds"] == 30


def test_statistics_ignore_the_time_outside_the_window():
    assert series.statistics(segs((-100, 1), (50, 3)), at(0), at(100))["mean"] == 2


def test_no_numeric_values():
    assert series.statistics(segs((0, "A"), (1, True)), at(0), at(10)) is None


def test_entry_at_the_instant_itself_is_not_next():
    assert series.next_entry(segs((0, "A"), (10, "RUNNING")), at(10), "RUNNING") is None


def test_publication_times_around_the_instant():
    a = series.value_at(segs((0, "NONE"), (9000, "NONE")), at(5000))
    assert (a.seen, a.after) == (at(0), at(9000)) and "before and after" in a.reason
    b = series.value_at(segs((0, "A"), (10, "A")), at(60))
    assert (b.seen, b.after) == (at(10), None)


def test_silent_gaps():
    u = [at(x) for x in (10, 20, 700, 710)]
    assert series.silent_gaps(u, at(0), at(720)) == [(at(20), at(700))]
    assert series.silent_gaps([], at(0), at(400)) == [(at(0), at(400))]
    assert series.silent_gaps(u, at(0), at(30)) == []


def test_microsecond_overflow_becomes_bad_response():
    """ISS-015: out-of-range integer timestamp must raise PBeastError, not OverflowError."""
    with pytest.raises(PBeastError) as e:
        series.points([{"datapoints": [[1760940000000000, "A"]]}])
    assert e.value.code == "bad_response"


def test_durations_preserves_literal_unknown_state_and_1ms_gap():
    """ISS-014: literal 'unknown' state must not be overwritten by unpublished gap time."""
    s = segs((0, "unknown"), (50, "unknown"), (60, None), (100, "RUNNING"))
    d = series.durations(s, at(0), at(100))
    assert d["state:unknown"] == pytest.approx(60.0)
    assert d["unknown"] == pytest.approx(40.0)
    assert sum(d.values()) == pytest.approx(100.0)
    # 1 ms gap at window start is preserved
    d_ms = series.durations(segs((0.001, "A"), (10, "A")), at(0), at(10))
    assert d_ms["unknown"] == pytest.approx(0.001)


def test_secondary_series_math_fixes():
    """ISS-034: 0==0.0 merges, duplicate-ms dip & NaN in statistics, unsorted silent_gaps."""
    assert len(segs((0, 0), (10, 0.0))) == 1
    s = segs((0, 100.0), (50, 0.0), (50, 100.0), (100, 100.0))
    st = series.statistics(s, at(0), at(100))
    assert st["min"] == 0.0 and st["max"] == 100.0

    s_nan = segs((0, 10.0), (20, float("nan")), (40, 10.0), (60, 10.0))
    st_nan = series.statistics(s_nan, at(0), at(60))
    assert st_nan["mean"] == pytest.approx(10.0)

    gaps = series.silent_gaps([at(500), at(10)], at(0), at(600))
    assert gaps == [(at(10), at(500))]


def test_weighted_median_and_fast_bisect_value_at():
    """ISS-020: O(N log N) weighted median & O(log N) value_at on 5000 segments."""
    import analytics
    assert analytics.weighted_median([(10.0, 1.0), (100.0, 99.0)]) == 100.0
    assert analytics.weighted_median([(10.0, 5.0), (20.0, 5.0)]) == 15.0
    big = [series.Segment(float(i), at(i), at(i)) for i in range(5000)]
    assert series.value_at(big, at(4999)).value == 4999.0
