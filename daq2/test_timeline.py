from datetime import datetime, timedelta, timezone

import pytest

import timeline
from timeline import Event

T0 = datetime(2025, 5, 15, 4, 0, tzinfo=timezone.utc)


def at(s):
    return T0 + timedelta(seconds=s)


def test_events_are_ordered_by_time_then_kind():
    ev = [Event(at(10), "state", "b"), Event(at(5), "fault", "a"), Event(at(10), "beam", "c")]
    assert [e.text for e in timeline.ordered(ev)] == ["a", "c", "b"]


def test_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        timeline.ordered([Event(at(0), "gossip", "x"), Event(at(1), "state", "y")])


def segs(points):
    """[(seconds, value)] -> segments, as the server builds them."""
    import series
    return series.segments([series.Point(at(s), v) for s, v in points])


def test_state_changes_become_events():
    s = segs([(0, "CONNECTED"), (60, "CONNECTED"), (90, "RUNNING"), (400, "RUNNING")])
    (e,) = timeline.state_events(s, at(0), at(500))
    assert e.time == at(90) and e.text == "Run Control state CONNECTED -> RUNNING"
    assert e.detail == {"from": "CONNECTED", "to": "RUNNING"}


def test_changes_outside_the_window_are_left_out():
    s = segs([(0, "NONE"), (100, "INITIAL"), (200, "CONFIGURED")])
    assert [e.detail["to"] for e in timeline.state_events(s, at(150), at(500))] == ["CONFIGURED"]
