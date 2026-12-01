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
    for name, (cls, attr, obj) in catalog.SERIES.items():
        try:
            pts = series.points(pbeast.read_series(pbeast.series_id(partition, cls, attr, obj), a, b))
            out[name] = f"{len(pts)} points" if pts else "no data in this window"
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
    for k, v in check(a.partition, timeutil.parse(a.time, a.timezone)).items():
        print(f"{k:20s} {v}")
