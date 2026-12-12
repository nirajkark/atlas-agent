"""Turn P-BEAST data points into statements about time.

A raw point is [milliseconds, value]. The server writes an unchanged value as two points
(first and last time it was published). [ms, null] is an "end of validity": from then on
the object was not published, so its value is unknown.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import timeutil
from errors import PBeastError

# A value counts as still in force this long after its last publication. The root controller
# was seen republishing about every 10 s, so minutes of silence mean "unknown".
MAX_STALENESS = timedelta(minutes=5)


@dataclass(frozen=True)
class Point:
    time: datetime
    value: object          # None = end of validity


def points(reply: list) -> list[Point]:
    """Points of the single series in a readSeries reply; [] if there is none."""
    if not reply:
        return []
    if len(reply) > 1:
        raise PBeastError("ambiguous_series", f"expected one series, got {len(reply)}")
    try:
        return sorted((Point(timeutil.from_millis(ms), v) for ms, v in reply[0]["datapoints"]),
                      key=lambda p: p.time)
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        raise PBeastError("bad_response", f"unexpected data points: {e}") from e


@dataclass(frozen=True)
class Segment:
    value: object
    start: datetime        # first time this value was seen
    end: datetime          # last time this value was seen


def _same(a, b) -> bool:
    return type(a) is type(b) and a == b       # in Python 1 == True and 0 == False


def segments(pts: list[Point]) -> list[Segment]:
    out: list[Segment] = []
    for p in pts:
        if out and _same(out[-1].value, p.value):
            out[-1] = Segment(p.value, out[-1].start, p.time)
        else:
            out.append(Segment(p.value, p.time, p.time))
    return out


@dataclass(frozen=True)
class At:
    known: bool
    value: object
    reason: str
    seen: datetime | None      # last certain publication at or before the instant
    after: datetime | None = None      # next publication of the same value, if any


def value_at(segs: list[Segment], t: datetime, max_staleness: timedelta = MAX_STALENESS) -> At:
    before = [s for s in segs if s.start <= t]
    if not before:
        return At(False, None, "no archived value at or before this time", None)
    s = before[-1]
    if s.value is None:
        return At(False, None, "the object was not published at this time", s.start)
    if t - s.end > max_staleness:
        return At(False, None, f"the last archived value is {t - s.end} old", s.end)
    if s.end <= t:
        return At(True, s.value, "archived value", s.end)
    return At(True, s.value, "same value archived before and after", s.start, s.end)


def changes(segs: list[Segment], start: datetime, end: datetime) -> list[tuple]:
    """(time, old value, new value) for every change with start <= time <= end."""
    return [(b.start, a.value, b.value) for a, b in zip(segs, segs[1:])
            if start <= b.start <= end]


def next_entry(segs: list[Segment], t: datetime, value) -> datetime | None:
    """First CHANGE into `value` after t; a first point (unknown past) does not count."""
    for when, _, new in changes(segs, t, datetime.max.replace(tzinfo=t.tzinfo)):
        if when > t and _same(new, value):
            return when
    return None


def durations(segs: list[Segment], start: datetime, end: datetime,
              max_staleness: timedelta = MAX_STALENESS) -> dict:
    """Seconds per value inside the window; time without a known value is 'unknown'.

    If a series literally publishes the string 'unknown', it is stored under
    'state:unknown' so it is never overwritten by unpublished gap time.
    """
    if end <= start:
        raise PBeastError("bad_window", "the end of the window must be after its start")
    total: dict = {}
    known_total = 0.0
    for i, s in enumerate(segs):
        nxt = segs[i + 1].start if i + 1 < len(segs) else end
        stop = min(nxt, end, nxt if s.value is None else s.end + max_staleness)
        sec = (stop - max(s.start, start)).total_seconds()
        if s.value is not None and sec > 0:
            label = str(s.value)
            if label == "unknown":
                label = "state:unknown"
            total[label] = total.get(label, 0.0) + sec
            known_total += sec
    unknown = (end - start).total_seconds() - known_total
    if unknown > 1e-6:
        total["unknown"] = unknown
    return total


def maybe_downsampled(pts: list[Point]) -> bool:
    """Raw times have sub-second digits; downsampled ones are whole seconds.

    readRawData is requested, but the server still downsamples very long series.
    """
    return len(pts) >= 100 and all(p.time.microsecond == 0 for p in pts)


def statistics(segs: list[Segment], start: datetime, end: datetime) -> dict | None:
    """min, max and time-weighted mean inside the window; None without numeric values."""
    total = weight = 0.0
    seen = []
    for i, s in enumerate(segs):
        if isinstance(s.value, bool) or not isinstance(s.value, (int, float)):
            continue
        nxt = segs[i + 1].start if i + 1 < len(segs) else end
        sec = (min(nxt, end, s.end + MAX_STALENESS) - max(s.start, start)).total_seconds()
        if sec > 0:
            seen.append(s.value)
            total, weight = total + s.value * sec, weight + sec
    if not seen:
        return None
    return {"min": min(seen), "max": max(seen), "mean": total / weight,
            "known_seconds": weight, "unknown_seconds": round(max(0.0, (end - start).total_seconds() - weight), 3)}


def silent_gaps(updates: list[datetime], start: datetime, end: datetime,
                limit: timedelta = MAX_STALENESS) -> list[tuple[datetime, datetime]]:
    """Parts of [start, end] without any publication for longer than `limit`."""
    marks = [start, *(u for u in updates if start < u < end), end]
    return [(a, b) for a, b in zip(marks, marks[1:]) if b - a > limit]
