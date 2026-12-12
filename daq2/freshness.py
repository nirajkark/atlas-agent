"""Archive freshness probing and lag annotation for DAQ-2 (extracted from server.py).

Thread-safe TTL cache around the newest archived timestamp (ISS-017, ISS-019) and allowlist-based
lag attribution (ISS-011).
"""

import threading
from datetime import timedelta

import catalog
import pbeast
import timeutil
from errors import PBeastError

FRESH_SEARCH = timedelta(days=60)
FRESH_STEP = timedelta(hours=1)
FRESH_CACHE = timedelta(minutes=10)
LAG_CHECK = timedelta(days=14)

_FRESH_OFFSETS = (
    timedelta(hours=0),
    timedelta(hours=4),
    timedelta(hours=24),
    timedelta(days=5),
    timedelta(days=20),
    FRESH_SEARCH,
)

_FRESH_LOCK = threading.Lock()
_fresh: dict = {}


def _newest(sid: str, now) -> tuple:
    """(newest publication time or None, requests made).

    Probes exponentially backward from `now` in 1-hour slices so a gap at `now - 60d` or an
    older outage inside the 60-day range cannot abort or skew the search, then refines inside
    the most recent non-empty interval without duplicate `pubs(lo)` calls.
    """
    n = 0

    def pubs(x):
        nonlocal n
        n += 1
        return pbeast.read_updates(sid, timeutil.to_seconds(x), timeutil.to_seconds(x + FRESH_STEP))

    hi = None
    lo = None
    best_vals = None
    for off in _FRESH_OFFSETS:
        probe_start = now - off - FRESH_STEP
        vals = pubs(probe_start)
        if vals:
            lo = probe_start
            best_vals = vals
            break
        hi = probe_start
    if best_vals is None:
        return None, n
    if hi is None:
        return timeutil.from_millis(max(best_vals)), n
    while hi - lo > FRESH_STEP:
        mid = lo + (hi - lo) / 2
        vals = pubs(mid)
        if vals:
            lo = mid
            best_vals = vals
        else:
            hi = mid
    return timeutil.from_millis(max(best_vals)), n


def _is_empty_data_reason(reason) -> bool:
    """Allowlist of reasons that genuinely represent missing/stale archive data."""
    if reason is None or reason == "no_data":
        return True
    return isinstance(reason, str) and reason.startswith((
        "no archived value",
        "the object was not published",
        "the last archived value is",
        "RUNNING was archived before",
    ))


def _freshness(refresh: bool = False) -> dict:
    now = timeutil.now()
    with _FRESH_LOCK:
        if _fresh and not refresh and now - _fresh["checked"] < FRESH_CACHE:
            return _fresh["reply"]
    p, c, a, o, _ = catalog.CONDITIONS["beam_energy"]
    sid = pbeast.series_id(p, c, a, o)
    newest, n = _newest(sid, now)
    if newest is None:
        return {"available": False, "reason": "no_data",
                "detail": f"no publications of {sid} in the last {FRESH_SEARCH.days} days",
                "requests": n, "series": sid}
    lag = max(0.0, (now - newest).total_seconds())
    t = timeutil.describe(newest)
    behind = round(lag / 3600, 1)
    text = (f"The archive is up to date (newest data {t['cern_local']})." if lag < 3600 else
            f"The newest archived data is from {t['cern_local']} ({behind} hours behind now). "
            "Times after this are not in the archive yet.")
    reply = {"conclusion": text, "available": True, "newest": t, "checked": timeutil.describe(now),
             "behind_hours": behind, "requests": n, "series": sid}
    with _FRESH_LOCK:
        _fresh.clear()
        _fresh.update(checked=now, newest=newest, reply=reply)
    return reply


def _add_lag(r, kwargs, freshness_fn=None) -> dict:
    """Add the archive's newest time to a no-data reply about a recent time after it."""
    if not isinstance(r, dict) or r.get("available", True) is not False:
        return r
    if not _is_empty_data_reason(r.get("reason")):
        return r
    when = kwargs.get("time") or kwargs.get("end")
    try:
        t = timeutil.parse(when, kwargs.get("timezone", "")) if when else None
        if t is None or timeutil.now() - t > LAG_CHECK:
            return r
        fn = freshness_fn or _freshness
        newest = fn()["newest"]
        with _FRESH_LOCK:
            newest_dt = _fresh.get("newest")
    except (PBeastError, ValueError, KeyError):
        return r
    if newest_dt is None or t <= newest_dt:
        return r
    note = (f"Not archived yet: the newest archived data is from {newest['cern_local']}; "
            "the archive copy lags behind, so this says nothing about what happened then.")
    return {**r, "conclusion": note, "archive_newest": newest, "reason": "not_archived_yet"}
