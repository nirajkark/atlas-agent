from datetime import datetime, timedelta, timezone

import series

T0 = datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc)


def pt(sec: int, val):
    return series.Point(T0 + timedelta(seconds=sec), val)


def test_segments_changes_and_value_at():
    segs = series.segments([pt(0, "NONE"), pt(60, "NONE"), pt(120, "INITIAL"), pt(180, "RUNNING")])
    assert len(segs) == 3
    ch = series.changes(segs, T0, T0 + timedelta(seconds=300))
    assert [(o, n) for _, o, n in ch] == [("NONE", "INITIAL"), ("INITIAL", "RUNNING")]
    at = series.value_at(segs, T0 + timedelta(seconds=150))
    assert at.known is True and at.value == "INITIAL"


def test_statistics_computes_min_max_and_weighted_mean():
    segs = series.segments([pt(0, 100.0), pt(60, 100.0), pt(60, 200.0), pt(120, 200.0)])
    st = series.statistics(segs, T0, T0 + timedelta(seconds=120))
    assert st["min"] == 100.0 and st["max"] == 200.0
    assert abs(st["mean"] - 150.0) < 1e-6
