"""Check access to P-BEAST and which catalogue entries really exist. Read-only and small.

    uv run python probe.py [-p ATLAS] [-t 2025-10-20T08:00 -z CERN]
Reads ten minutes per known series.
"""

import argparse
from datetime import timedelta

import catalog
import pbeast
import series
import timeutil
from errors import PBeastError


def check(partition: str, t) -> dict[str, str]:
    out = {}
    a, b = timeutil.to_seconds(t), timeutil.to_seconds(t + timedelta(minutes=10))
    for name in catalog.SERIES:
        cls, attr, obj = catalog.series(name, partition)
        try:
            pts = series.points(pbeast.read_series(pbeast.series_id(partition, cls, attr, obj), a, b))
            out[name] = f"{len(pts)} points" if pts else "no data in this window"
        except PBeastError as e:
            out[name] = f"{e.code}: {e.detail[:80]}"
    return out


def check_ros(partition: str, t) -> dict[str, str]:
    """Check the multi-object ROS panel patterns over a short 2-minute window."""
    out = {}
    a, b = timeutil.to_seconds(t - timedelta(minutes=2)), timeutil.to_seconds(t + timedelta(seconds=1))
    for name, (cls, attr, regex, *_rest) in catalog.ROS_PANELS.items():
        try:
            raw = pbeast.read_series(pbeast.series_id(partition, cls, attr, regex), a, b, regexp=True)
            out[name] = f"{len(raw)} series" if raw else "no data in this window"
        except PBeastError as e:
            out[name] = f"{e.code}: {e.detail[:80]}"
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--partition", default="ATLAS")
    ap.add_argument("-t", "--time", default="2025-10-20T08:00")
    ap.add_argument("-z", "--timezone", default="CERN")
    a = ap.parse_args()
    try:
        print("health:", pbeast.health())
    except PBeastError as e:
        raise SystemExit(f"health: {e}")
    parsed = timeutil.parse(a.time, a.timezone)
    for k, v in check(a.partition, parsed).items():
        print(f"{k:24s} {v}")
    for k, v in check_ros(a.partition, parsed).items():
        print(f"{k:24s} {v}")
