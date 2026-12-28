"""Turn P-BEAST data points into factual segments, values, transitions, durations, and statistics.

A raw P-BEAST point is `[milliseconds, value]`. The server writes an unchanged value as two points
(first and last time it was published). `[ms, null]` is P-BEAST's end-of-validity marker: from that
timestamp until the next non-null point, the object was not published (unknown).

No unverified staleness cutoff is assumed here: `value_at()` reports the archived value together
with its exact `seen` (`published_before`) and `after` (`published_after`) timestamps.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from datetime import datetime

from ..errors import PBeastError
from . import timeutil


@dataclass(frozen=True)
class Point:
    time: datetime
    value: object  # None = P-BEAST end of validity


def points(reply: list) -> list[Point]:
    """Points of the single series in a `readSeries` reply; `[]` if there is none."""
    if not reply:
        return []
    if len(reply) > 1:
        raise PBeastError("ambiguous_series", f"expected one series, got {len(reply)}")
    try:
        return sorted(
            (Point(timeutil.from_millis(ms), v) for ms, v in reply[0]["datapoints"]),
            key=lambda p: p.time,
        )
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        raise PBeastError("bad_response", f"unexpected data points: {e}") from e


@dataclass(frozen=True)
class Segment:
    value: object
    start: datetime  # first time this value was seen
    end: datetime  # last time this value was seen


def _same(a, b) -> bool:
    # Keep bool distinct from int/float (in Python 1 == True and 0 == False), but treat 0 == 0.0.
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def segments(pts: list[Point]) -> list[Segment]:
    ordered = (
        sorted(pts, key=lambda p: p.time)
        if len(pts) > 1 and any(a.time > b.time for a, b in zip(pts, pts[1:], strict=False))
        else pts
    )
    out: list[Segment] = []
    for p in ordered:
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
    seen: datetime | None  # last archived publication at or before the instant
    after: datetime | None = None  # next archived publication of the same value, if any


def value_at(segs: list[Segment], t: datetime) -> At:
    """Archived value in force at `t` based strictly on P-BEAST points and end-of-validity markers."""
    idx = bisect.bisect_right(segs, t, key=lambda s: s.start)
    if idx == 0:
        return At(False, None, "no archived value at or before this time", None)
    s = segs[idx - 1]
    if s.value is None:
        return At(
            False,
            None,
            "the object was not published at this time (end of validity)",
            s.start,
        )
    if s.end <= t:
        return At(True, s.value, "last archived value at or before this time", s.end)
    return At(True, s.value, "same value archived before and after", s.start, s.end)


def changes(segs: list[Segment], start: datetime, end: datetime) -> list[tuple]:
    """`(time, old_value, new_value)` for every change with `start <= time <= end`."""
    return [
        (b.start, a.value, b.value)
        for a, b in zip(segs, segs[1:], strict=False)
        if start <= b.start <= end
    ]


def next_entry(segs: list[Segment], t: datetime, value) -> datetime | None:
    """First change into `value` after `t`; an initial point without a prior state does not count."""
    for _, b in zip(segs, segs[1:], strict=False):
        if b.start > t and _same(b.value, value):
            return b.start
    return None


def durations(segs: list[Segment], start: datetime, end: datetime) -> dict:
    """Seconds per value inside `[start, end]`; unpublished gaps are `'unknown'`."""
    if end <= start:
        raise PBeastError("bad_window", "the end of the window must be after its start")
    total: dict = {}
    known_total = 0.0
    for i, s in enumerate(segs):
        nxt = segs[i + 1].start if i + 1 < len(segs) else end
        stop = min(nxt, end)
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
    """True when `readSeries` hit `MAX_POINTS` (5000) or returned mostly whole-second timestamps."""
    if len(pts) >= 5000:
        return True
    if len(pts) < 100:
        return False
    interior = pts[1:-1]
    whole = sum(1 for p in interior if p.time.microsecond == 0)
    return whole / len(interior) >= 0.95


def statistics(segs: list[Segment], start: datetime, end: datetime) -> dict | None:
    """Min, max, and time-weighted mean inside `[start, end]`; `None` without finite numbers."""
    total = weight = 0.0
    seen = []
    for i, s in enumerate(segs):
        if (
            isinstance(s.value, bool)
            or not isinstance(s.value, (int, float))
            or not math.isfinite(s.value)
        ):
            continue
        nxt = segs[i + 1].start if i + 1 < len(segs) else end
        sec = (min(nxt, end) - max(s.start, start)).total_seconds()
        if sec > 0:
            seen.append(s.value)
            total, weight = total + s.value * sec, weight + sec
        elif start <= s.start <= end:
            seen.append(s.value)
    if not seen:
        return None
    mean = total / weight if weight > 0 else sum(seen) / len(seen)
    return {
        "min": min(seen),
        "max": max(seen),
        "mean": mean,
        "known_seconds": weight,
        "unknown_seconds": round(max(0.0, (end - start).total_seconds() - weight), 3),
    }
