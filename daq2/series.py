"""Turn P-BEAST data points into statements about time.

A raw point is [milliseconds, value]. The server writes an unchanged value as two points
(first and last time it was published). [ms, null] is an "end of validity": from then on
the object was not published, so its value is unknown.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import timeutil
from errors import PBeastError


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
    except (KeyError, TypeError, ValueError) as e:
        raise PBeastError("bad_response", f"unexpected data points: {e}") from e
