"""Unit tests for `tdaq_is_archive.series`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tdaq_is_archive.domain import series

T0 = datetime(2025, 10, 20, 6, 0, tzinfo=UTC)


def pt(sec: int, val):
    return series.Point(T0 + timedelta(seconds=sec), val)


def test_segments_changes_and_value_at():
    segs = series.segments([pt(0, "NONE"), pt(60, "NONE"), pt(120, "INITIAL"), pt(180, "RUNNING")])
    assert len(segs) == 3
    ch = series.changes(segs, T0, T0 + timedelta(seconds=300))
    assert [(o, n) for _, o, n in ch] == [("NONE", "INITIAL"), ("INITIAL", "RUNNING")]
    at = series.value_at(segs, T0 + timedelta(seconds=150))
    assert at.known is True and at.value == "INITIAL"
    assert series.next_entry(segs, T0 + timedelta(seconds=150), "RUNNING") == T0 + timedelta(
        seconds=180
    )


def test_end_of_validity_and_durations():
    segs = series.segments([pt(0, "RUNNING"), pt(60, None), pt(90, "CONNECTED")])
    at_gap = series.value_at(segs, T0 + timedelta(seconds=75))
    assert at_gap.known is False
    assert "end of validity" in at_gap.reason

    durs = series.durations(segs, T0, T0 + timedelta(seconds=120))
    assert durs == {"RUNNING": 60.0, "CONNECTED": 30.0, "unknown": 30.0}


def test_statistics_computes_min_max_and_weighted_mean():
    segs = series.segments([pt(0, 100.0), pt(60, 100.0), pt(60, 200.0), pt(120, 200.0)])
    st = series.statistics(segs, T0, T0 + timedelta(seconds=120))
    assert st is not None
    assert st["min"] == 100.0 and st["max"] == 200.0
    assert abs(st["mean"] - 150.0) < 1e-6
