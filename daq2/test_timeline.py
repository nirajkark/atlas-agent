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
