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
