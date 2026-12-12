"""DAQ-2: read-only MCP server for archived ATLAS TDAQ data in P-BEAST.

Run (stdio):  uv run python server.py
Environment:  PBEAST_URL, PBEAST_CA_BUNDLE, TDAQ_MEANING (on|off, default on)
"""

import functools
import logging
import math
import os
import re
import statistics
from datetime import timedelta

from fastmcp import FastMCP
from tdaq_common import servers, tdaq

import catalog
import pbeast
import series
import timeline
import timeutil
from errors import PBeastError

mcp = FastMCP("atlas-pbeast", instructions=(
    "Read-only access to ARCHIVED ATLAS TDAQ data (P-BEAST). Answer only from tool results. "
    "Every time needs a time zone; always state the zone in your answer. If available=false "
    "or a value is unknown, say so and why; missing data never means 'not running'."))

# Read-only registration, errors as available=false, long text cut, optional call log.
_registered = servers.read_only_tool(mcp, PBeastError, PBeastError.as_dict)


def tool(fn):
    """Register a read-only tool; a reply without data for a recent time that the archive copy
    does not reach yet says so (A9), instead of leaving the model to guess "not running"."""
    @functools.wraps(fn)
    def with_lag(*args, **kwargs):
        try:
            r = fn(*args, **kwargs)
        except PBeastError as e:
            r = PBeastError.as_dict(e)
        return _add_lag(r, kwargs)
    return _registered(with_lag)

# Meaning layer (Stage 3): tools that apply an agreed rule (taking data, problem, stable beams).
# TDAQ_MEANING=off removes them and their hints, to measure what they add on the same questions.
MEANING = os.environ.get("TDAQ_MEANING", "on").lower() != "off"
MEANING_TOOLS = ("get_taking_data_at", "get_taking_data_periods", "get_problem_at",
                 "get_problem_periods", "get_stable_beams_at", "get_stable_beams_periods",
                 "get_rate_anomalies", "get_incident_timeline")


# Upgrade plan A9: the archive copy we read lags behind (a week on 2026-12-10, two days on
# 2026-12-12). The newest data is found with a binary search of 1-hour windows over a series
# published every second all year (LHC beam energy), about 13 small requests, cached.
FRESH_SEARCH = timedelta(days=60)
FRESH_STEP = timedelta(hours=1)
FRESH_CACHE = timedelta(minutes=10)
_fresh: dict = {}


_FRESH_OFFSETS = (
    timedelta(hours=0),
    timedelta(hours=4),
    timedelta(hours=24),
    timedelta(days=5),
    timedelta(days=20),
    FRESH_SEARCH,
)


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


LAG_CHECK = timedelta(days=14)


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


def _add_lag(r, kwargs) -> dict:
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
        newest = _freshness()["newest"]
    except (PBeastError, ValueError, KeyError):
        return r
    if t <= _fresh["newest"]:
        return r
    note = (f"Not archived yet: the newest archived data is from {newest['cern_local']}; "
            "the archive copy lags behind, so this says nothing about what happened then.")
    return {**r, "conclusion": note, "archive_newest": newest, "reason": "not_archived_yet"}


@tool
def get_data_freshness(refresh: bool = False) -> dict:
    """How recent is the archive? The newest archived time. The archive is a copy that lags
    behind: for any question about the last days, check this first. A time after `newest` is
    not archived YET; never say that nothing happened then. refresh=true skips the 10-minute
    cache."""
    return _freshness(refresh)


def _freshness(refresh: bool = False) -> dict:
    now = timeutil.now()
    if _fresh and not refresh and now - _fresh["checked"] < FRESH_CACHE:
        return _fresh["reply"]
    p, c, a, o, _ = catalog.CONDITIONS["beam_energy"]
    sid = pbeast.series_id(p, c, a, o)
    newest, n = _newest(sid, now)
    if newest is None:
        raise PBeastError("no_data", f"no archived data in the last {FRESH_SEARCH.days} days")
    behind = now - newest
    hours = round(behind.total_seconds() / 3600, 1)
    reply = {"conclusion": f"The newest archived data is from {timeutil.describe(newest)['cern_local']}"
                           f" ({hours} hours ago). Times after that are not in the archive yet.",
             "available": True, "newest": timeutil.describe(newest),
             "checked_at": timeutil.describe(now), "behind_hours": hours,
             "basis": f"last publication of {sid}, published about every second; found with "
                      f"{n} requests of {int(FRESH_STEP.total_seconds() // 3600)} h",
             "series": sid}
    _fresh.update(checked=now, reply=reply, newest=newest)
    return reply


@tool
def pbeast_health(list_servers: bool = False) -> dict:
    """Is the P-BEAST archive service reachable and healthy?"""
    h = pbeast.health()
    r = {"available": True, "healthy": h.get("healthy")}
    if list_servers:
        r["servers"] = [s.get("name") for s in h.get("servers", [])]
    return r


def _filtered(names: list[str], contains: str, limit: int = 100) -> dict:
    hit = [n for n in names if contains.lower() in n.lower()]
    return {"available": True, "total": len(hit), "names": hit[:limit],
            "truncated": len(hit) > limit or len(names) >= pbeast.MAX_NAMES}


@tool
def list_partitions(name_contains: str = "") -> dict:
    """Partitions that have archived data. Being listed does not mean it was running."""
    return _filtered(pbeast.partitions(), name_contains)


@tool
def list_classes(partition: str, name_contains: str = "") -> dict:
    """IS classes (types) archived for a partition, e.g. RCStateInfo."""
    return _filtered(pbeast.classes(partition), name_contains)


@tool
def list_attributes(partition: str, is_class: str, name_contains: str = "") -> dict:
    """Attributes archived for an IS class."""
    return _filtered(pbeast.attributes(partition, is_class), name_contains)


def _window(start: str, end: str, tz: str | None):
    a, b = timeutil.parse(start, tz), timeutil.parse(end, tz)
    timeutil.check_window(a, b)
    return a, min(b, timeutil.now())


@tool
def list_objects(partition: str, is_class: str, attribute: str, start: str, end: str,
                 timezone: str = "", name_contains: str = "") -> dict:
    """Objects whose attribute was archived between two times (at most 2 hours apart)."""
    a, b = _window(start, end, timezone)
    names = pbeast.objects(partition, is_class, attribute, timeutil.to_seconds(a),
                           timeutil.to_seconds(b))
    return {**_filtered(names, name_contains), "from": timeutil.describe(a),
            "to": timeutil.describe(b)}


def _load(partition: str, cls: str, attr: str, obj: str, a, b, prev: int = 60):
    """(segments, provenance) for one series in a window."""
    sid = pbeast.series_id(partition, cls, attr, obj)
    pts = series.points(pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b),
                                           prev_seconds=prev))
    return series.segments(pts), {
        "series": sid, "points": len(pts), "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        "queried_from": timeutil.describe(a), "queried_to": timeutil.describe(b),
        **({"warning": "the server may have downsampled this series; exact change times are "
                       "approximate"} if series.maybe_downsampled(pts) else {})}


def _published(at) -> dict:
    """When the value really was published around the time asked about.

    Between the two, P-BEAST archived no change; nothing need have been published then.
    """
    return {"published_before": timeutil.describe(at.seen) if at.seen else None,
            "published_after": timeutil.describe(at.after) if at.after else None}


LOOK_BACK = timedelta(minutes=15)


def _state_at(partition: str, t, look_ahead: timedelta = timedelta(seconds=1)):
    """(At, segments, provenance) of the top controller's state at t, with the staleness rule."""
    a, b = t - LOOK_BACK, t + look_ahead
    timeutil.check_window(a, b)
    b = min(b, timeutil.now())
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    at = series.value_at(segs, t)
    if at.known and at.value == "RUNNING":
        # A running controller publishes about every 20 s (checked on real data); an idle one
        # may be silent for hours, so this applies to RUNNING only. Skip the extra query if a
        # known endpoint is already within MAX_STALENESS of t.
        near_endpoint = (
            (at.seen is not None and abs(t - at.seen) <= series.MAX_STALENESS)
            or (at.after is not None and abs(at.after - t) <= series.MAX_STALENESS)
        )
        if not near_endpoint:
            near = pbeast.read_updates(src["series"], timeutil.to_seconds(t - series.MAX_STALENESS),
                                       timeutil.to_seconds(t + series.MAX_STALENESS) + 1)
            if not near and timeutil.now() - t > series.MAX_STALENESS:
                at = series.At(False, None, "RUNNING was archived before and after, but nothing was "
                               "published within 5 minutes of this time", at.seen, at.after)
    return at, segs, src


@tool
def get_state_at(partition: str, time: str, timezone: str = "",
                 look_ahead_minutes: int = 60) -> dict:
    """Was a partition running at (or around) a time? Archived run-control state then, and
    when it next entered RUNNING.

    `time` is ISO; give an offset or `timezone` ('CERN' or 'UTC'). `running` is true only for
    state RUNNING, and null when the state is unknown: no archived data does NOT mean "not
    running". `next_running` is null if RUNNING was not entered in the part searched.
    """
    t = timeutil.parse(time, timezone)
    if look_ahead_minutes < 0:
        raise PBeastError("bad_window", "look_ahead_minutes must not be negative")
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    at, segs, src = _state_at(partition, t, timedelta(minutes=look_ahead_minutes))
    nxt = series.next_entry(segs, t, "RUNNING")
    when = timeutil.describe(t)["cern_local"]
    if not at.known:
        text = f"It is unknown whether {partition} was running at {when}: {at.reason}."
    elif at.value == "RUNNING":
        text = f"{partition} was running at {when}."
    else:
        text = f"{partition} was not running at {when} (state {at.value})."
    if nxt:
        text += f" It entered RUNNING at {timeutil.describe(nxt)['cern_local']}."
    return {"conclusion": text,
            "partition": partition, "available": at.known, "time": timeutil.describe(t),
            "state": at.value, "running": at.value == "RUNNING" if at.known else None,
            "basis": at.reason,
            **_published(at),
            "next_running": timeutil.describe(nxt) if nxt else None,
            **({"note": "RUNNING means a run is in progress; it does not show that data was "
                        "taken. For that use get_taking_data_at."}
               if MEANING and at.known and at.value == "RUNNING" else {}),
            **src}


# Supervisor (TDAQ expert), 2026-12-11: "RunControl in RUNNING state, but no L1 rate = not taking
# data". The L1 rate is the one of the Basic Dashboard (catalog l1_rate, HLTSV Rate).
TAKING_DATA_RULE = "taking data = Run Control state RUNNING and L1 rate above 0"
RATE_LOOK_BACK = timedelta(minutes=2)


def _taking(state: series.At, rate: series.At) -> tuple[bool | None, str]:
    """(taking data?, why) from the state and the L1 rate at one instant."""
    if not state.known:
        return None, f"the run state is unknown ({state.reason})"
    if state.value != "RUNNING":
        return False, f"no run in progress (state {state.value})"
    if not rate.known:
        return None, f"a run was in progress, but the L1 rate is unknown ({rate.reason})"
    if not isinstance(rate.value, (int, float)):
        return None, f"unexpected L1 rate value {rate.value!r}"
    if rate.value > 0:
        return True, f"run in progress (RUNNING) and L1 rate {rate.value} Hz"
    return False, "run in progress (RUNNING), but the L1 rate was 0 Hz: no triggers"


@tool
def get_taking_data_at(time: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Was ATLAS taking data at a time? Use this, not get_state_at, for "taking data",
    "collecting data" or "data taking" questions.

    Rule: taking data = Run Control state RUNNING AND L1 rate above 0. RUNNING with an L1 rate
    of 0 is NOT taking data. `taking_data` is null when the state, or the rate while RUNNING, is
    unknown. Says nothing about beams: stable beams is get_lhc_at.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    state, _, src = _state_at(partition, t)
    rate, rsrc = series.At(False, None, "not needed", None), None
    if state.known and state.value == "RUNNING":
        segs, rsrc = _load(partition, *catalog.SERIES["l1_rate"], t - RATE_LOOK_BACK,
                           t + timedelta(seconds=1))
        rate = series.value_at(segs, t)
    taking, why = _taking(state, rate)
    when = timeutil.describe(t)["cern_local"]
    if taking is None:
        text = f"It is unknown whether {partition} was taking data at {when}: {why}."
    elif taking:
        text = f"{partition} was taking data at {when}: {why}."
    else:
        text = f"{partition} was not taking data at {when}: {why}."
    return {"conclusion": text, "partition": partition, "time": timeutil.describe(t),
            "available": taking is not None, "taking_data": taking, "basis": why,
            "rule": TAKING_DATA_RULE,
            "state": state.value, "run_in_progress": (state.value == "RUNNING"
                                                      if state.known else None),
            "l1_rate": ({"value": rate.value, "unit": "Hz", "basis": rate.reason,
                         **_published(rate), "series": rsrc["series"]} if rsrc else None),
            "series": src["series"], "source": src["source"]}


MAX_PERIODS = 50


@tool
def get_taking_data_periods(start: str, end: str, timezone: str = "",
                            partition: str = "ATLAS") -> dict:
    """When was ATLAS taking data between two times (at most 2 hours apart)? Periods of taking
    data, not taking data and unknown, with their reasons.

    Same rule as get_taking_data_at: Run Control RUNNING and L1 rate above 0. Use it for "when
    did ATLAS stop/start taking data" and "was it RUNNING without triggers".
    """
    a, b = _window(start, end, timezone)
    ssegs, src = _load(partition, *catalog.run_control(partition), a - LOOK_BACK, b)
    rsegs, rsrc = _load(partition, *catalog.SERIES["l1_rate"], a - RATE_LOOK_BACK, b)
    # Values change only at a segment start, or become unknown when they grow stale.
    marks = {a}
    for s in [*ssegs, *rsegs]:
        for m in (s.start, s.end + series.MAX_STALENESS):
            if a < m < b:
                marks.add(m)
    periods = []
    for m in sorted(marks):
        taking, why = _taking(series.value_at(ssegs, m), series.value_at(rsegs, m))
        if periods and periods[-1]["taking_data"] is taking and periods[-1]["basis"] == why:
            continue
        if periods and periods[-1]["taking_data"] is taking and taking is True:
            continue                     # the rate value changed, still taking data
        periods.append({"taking_data": taking, "basis": why, "from": m})
    for p, nxt in zip(periods, [*periods[1:], None]):
        p["to"] = nxt["from"] if nxt else b
        p["seconds"] = round((p["to"] - p["from"]).total_seconds(), 1)
        p["from"], p["to"] = timeutil.describe(p["from"]), timeutil.describe(p["to"])
        if p["taking_data"]:
            p["basis"] = "run in progress (RUNNING) and L1 rate above 0"
    total = {k: round(sum(p["seconds"] for p in periods if p["taking_data"] is v), 1)
             for k, v in (("taking_data", True), ("not_taking_data", False), ("unknown", None))}
    return {"partition": partition, "available": bool(ssegs), "rule": TAKING_DATA_RULE,
            "from": timeutil.describe(a), "to": timeutil.describe(b),
            "seconds": total, "total_periods": len(periods),
            "truncated": len(periods) > MAX_PERIODS, "periods": periods[:MAX_PERIODS],
            "series": [src["series"], rsrc["series"]], "source": src["source"],
            "cause": "not recorded in the archive"}


# Upgrade plan A3: rate anomalies found in code, not by the model (it misses short dips in long
# series). Thresholds are part of every reply so a person can judge them.
DIP_FRACTION = 0.10
ANOMALY_RULE = ("zero_while_running = Run Control RUNNING and L1 rate 0; dip = RUNNING and L1 "
                f"rate above 0 but below {DIP_FRACTION:.0%} of the median L1 rate while RUNNING "
                "in the asked window; rate_unknown = RUNNING but no L1 rate in force")
MAX_ANOMALIES = 30


def _rate_kind(state: series.At, rate: series.At, dip_below: float | None) -> str | None:
    """Anomaly at one instant, or None (no run, unknown state, or a normal rate)."""
    if not state.known or state.value != "RUNNING":
        return None
    if not rate.known or not isinstance(rate.value, (int, float)):
        return "rate_unknown"
    if rate.value <= 0:
        return "zero_while_running"
    if dip_below is not None and rate.value < dip_below:
        return "dip"
    return None


def _scan_rates(ssegs, rsegs, a, b) -> tuple[list[dict], float | None, bool]:
    """(anomalies with datetime "_from"/"_to", median rate while RUNNING, any run with a rate)
    in [a, b], from the run-state and L1-rate segments. Shared by get_rate_anomalies and the
    incident timeline."""
    marks = {a}
    for s in [*ssegs, *rsegs]:
        for m in (s.start, s.end + series.MAX_STALENESS):
            if a < m < b:
                marks.add(m)
    marks = sorted(marks)
    at = [(m, series.value_at(ssegs, m), series.value_at(rsegs, m)) for m in marks]
    running = [r.value for _, st, r in at if st.known and st.value == "RUNNING" and r.known
               and isinstance(r.value, (int, float)) and r.value > 0]
    # Median over marks weighted by how long each value held, so a dip does not lower it much.
    weighted = []
    for (m, st, r), nxt in zip(at, [*marks[1:], b]):
        if st.known and st.value == "RUNNING" and r.known and isinstance(r.value, (int, float)) \
                and r.value > 0:
            weighted += [r.value] * max(1, int((nxt - m).total_seconds()))
    median = statistics.median(weighted) if weighted else None
    dip_below = median * DIP_FRACTION if median else None
    found = []
    for (m, st, r), nxt in zip(at, [*marks[1:], b]):
        kind = _rate_kind(st, r, dip_below)
        low = r.value if r.known and isinstance(r.value, (int, float)) else None
        if found and found[-1]["kind"] == kind and found[-1]["_to"] == m:
            found[-1]["_to"] = nxt
            if low is not None:
                found[-1]["lowest_hz"] = min(found[-1]["lowest_hz"], low) \
                    if found[-1]["lowest_hz"] is not None else low
        elif kind:
            found.append({"kind": kind, "_from": m, "_to": nxt, "lowest_hz": low})
    return found, median, bool(running)


@tool
def get_rate_anomalies(start: str, end: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Find L1 rate problems during runs between two times (at most 2 hours apart): zero rate
    while RUNNING, short dips, and RUNNING with no rate. Use it for "was the rate OK", "were
    there rate drops/dips/glitches", "did the trigger stop during the run".

    Rule (also in `rule`): a dip is a rate below 10% of the median rate while RUNNING in this
    window. Reports what happened and when, never why.
    """
    a, b = _window(start, end, timezone)
    ssegs, src = _load(partition, *catalog.run_control(partition), a - LOOK_BACK, b)
    rsegs, rsrc = _load(partition, *catalog.SERIES["l1_rate"], a - RATE_LOOK_BACK, b)
    found, median, running = _scan_rates(ssegs, rsegs, a, b)
    dip_below = median * DIP_FRACTION if median else None
    for f in found:
        t0, t1 = f.pop("_from"), f.pop("_to")
        f.update({"from": timeutil.describe(t0), "to": timeutil.describe(t1),
                  "seconds": round((t1 - t0).total_seconds(), 1)})
        if t1 == b:
            f["note"] = "still going at the end of the asked window"
    counts = {k: sum(f["kind"] == k for f in found)
              for k in ("zero_while_running", "dip", "rate_unknown")}
    when = (f"between {timeutil.describe(a)['cern_local']} and "
            f"{timeutil.describe(b)['cern_local']}")
    if not ssegs:
        text = f"Unknown: no run state of {partition} was archived {when}."
    elif not running and not found:
        text = f"{partition} had no run in progress {when}, so there is no rate to check."
    elif not found:
        text = f"No rate anomaly {when}: the L1 rate stayed above 0 and above the dip threshold."
    else:
        parts = [f"{n} {k.replace('_', ' ')}" for k, n in counts.items() if n]
        text = f"{partition} had {', '.join(parts)} {when}."
    return {"conclusion": text, "partition": partition, "available": bool(ssegs),
            "rule": ANOMALY_RULE, "median_rate_while_running_hz": median,
            "dip_threshold_hz": round(dip_below, 3) if dip_below else None,
            "from": timeutil.describe(a), "to": timeutil.describe(b), "counts": counts,
            "truncated": len(found) > MAX_ANOMALIES, "anomalies": found[:MAX_ANOMALIES],
            "series": [src["series"], rsrc["series"]], "source": src["source"],
            "cause": "not recorded in the archive"}


TIMELINE_RULE = ("events in time order from the archived series; the order of two events is "
                 "never evidence that one caused the other")


@tool
def get_incident_timeline(start: str, end: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """What happened between two times (at most 2 hours apart), in time order: Run Control state
    changes (with the time spent in each state), the top controller's fault flag and error
    reasons, L1 rate drops (zero or dips, as get_rate_anomalies), new run numbers, LHC beam mode
    changes, and stop reasons recorded by Run Control (e.g. BeamDump caused
    by LHC: the only cause the archive records; quote it as recorded). Use it for "what happened", "sequence of events", "what went on during the stop".
    Gives the order of events, never why: do not say one event caused another.
    """
    a, b = _window(start, end, timezone)
    who = catalog.run_control(partition)[2].removeprefix("RunCtrl.")
    ssegs, src = _load(partition, *catalog.run_control(partition), a - LOOK_BACK, b)
    events = timeline.state_events(ssegs, a, b)
    unavailable = []

    def part(name, read, to_events):
        """One more source; if it cannot be read, say so instead of failing the timeline."""
        nonlocal events
        try:
            events += to_events(read())
        except PBeastError as e:
            unavailable.append({"source": name, "reason": e.code, "detail": e.detail})

    rc = lambda attr: _load(partition, *catalog.run_control(partition, attr), a - LOOK_BACK, b)[0]
    part("fault flag", lambda: rc("fault"), lambda g: timeline.fault_events(g, a, b, who))
    part("error reasons", lambda: rc("errorReasons"), lambda g: timeline.error_events(g, a, b, who))
    part("LHC beam mode", lambda: _lhc("beam_mode", a - LOOK_BACK, b)[0],
         lambda g: timeline.beam_events(g, a, b))
    part("stop reason", lambda: [
        _load(partition, "StopWhileBeamInfo", attr, "RunParams.StopWhileBeam", a, b, prev=0)[0]
        for attr in ("reasonString", "causedByString")],
        lambda g: timeline.stop_reason_events(*g, a, b))
    part("run number", lambda: _load(partition, *catalog.SERIES["run_number"], a - LOOK_BACK, b,
                                     prev=RUN_PREV)[0],
         lambda g: timeline.run_events(g, a, b))

    def rates(rsegs):
        found, median, _ = _scan_rates(ssegs, rsegs, a, b)
        return timeline.rate_events(found, b, median * DIP_FRACTION if median else None)
    part("L1 rate", lambda: _load(partition, *catalog.SERIES["l1_rate"], a - RATE_LOOK_BACK, b)[0],
         rates)
    kept, left = timeline.cap(events)
    when = f"between {timeutil.describe(a)['cern_local']} and {timeutil.describe(b)['cern_local']}"
    ongoing_stop = None
    if ssegs:
        at_a = series.value_at(ssegs, a)
        if at_a.known and at_a.value in timeline.STOP_STEPS:
            first_ch = next((e.time for e in events if e.kind == "state"), None)
            stop_end = first_ch or b
            ongoing_stop = (at_a.value, max(0.0, (stop_end - a).total_seconds()), first_ch is None)
    text = (timeline.conclusion(events, partition, when, ongoing_stop_step=ongoing_stop) if ssegs
            else f"Unknown: no run state of {partition} was archived {when}.")
    if left:
        text += f" Only the first {len(kept)} events are listed; ask for a shorter window."
    return {"conclusion": text, "partition": partition, "available": bool(ssegs),
            "rule": TIMELINE_RULE,
            "from": timeutil.describe(a), "to": timeutil.describe(b),
            "counts": timeline.counts(events), "events": [timeline.as_dict(e) for e in kept],
            "left_out": left, "unavailable": unavailable, "source": src["source"],
            "cause": "not recorded in the archive"}


MAX_REASONS = 20


def _flat(v) -> list[str]:
    return timeline.flat(v)


def _reasons(v) -> list[dict]:
    return [timeline.reason(r) for r in _flat(v)[:MAX_REASONS]]


def _problem_values(partition: str, a, b) -> dict:
    """Segments of the top controller's fault, errorReasons and badChildren in [a, b]."""
    out = {}
    for attr in ("fault", "errorReasons", "badChildren"):
        out[attr] = _load(partition, *catalog.run_control(partition, attr), a, b)
    return out


def _problem(fault: series.At, reasons: series.At, bad: series.At) -> tuple[bool | None, str]:
    if not fault.known:
        return None, f"the fault flag is unknown ({fault.reason})"
    if fault.value in (1, True):
        return True, "the top run controller had its fault flag set"
    if fault.value in (0, False):
        return False, "the top run controller's fault flag was not set"
    return None, f"unexpected fault value {fault.value!r}"


@tool
def get_problem_at(time: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Did the top run controller (RootController) report a problem at a time? Use this for
    "problem", "fault", "error" or "was something wrong" questions about a partition.

    problem = the controller's fault flag (set when it has error reasons). Gives the error
    reasons (child: text (CODE)) and the bad children it named. `problem` is null when the flag
    is unknown. The run state is NOT a problem: a stopped run (GTHSTOPPED, NONE, ...) is not a
    fault. The archive records which child reported an error, not why.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)
    vals = _problem_values(partition, a, b)
    fault, reasons, bad = (series.value_at(vals[k][0], t) for k in
                           ("fault", "errorReasons", "badChildren"))
    problem, why = _problem(fault, reasons, bad)
    when = timeutil.describe(t)["cern_local"]
    names = [tdaq.sanitize_text(n, max_len=120) for n in (_flat(bad.value) if bad.known else [])]
    errs = _reasons(reasons.value) if reasons.known else []
    ctl = catalog.run_control(partition)[2]
    if problem is None:
        text = f"It is unknown whether {ctl} of {partition} reported a problem at {when}: {why}."
    elif problem:
        text = (f"Yes: {ctl} of {partition} reported a problem at {when}"
                + (f"; bad children: {', '.join(names)}" if names else "") + ".")
    else:
        text = f"No: {ctl} of {partition} reported no problem at {when} (fault flag not set)."
    return {"conclusion": text, "partition": partition, "controller": ctl,
            "time": timeutil.describe(t), "available": problem is not None, "problem": problem,
            "basis": why, "fault": fault.value, **_published(fault),
            "error_reasons": errs if reasons.known else None,
            "bad_children": names if bad.known else None,
            "unknowns": [k for k, v in (("error_reasons", reasons), ("bad_children", bad))
                         if not v.known] or None,
            "cause": "the archive records which child reported an error, not why",
            "series": vals["fault"][1]["series"], "source": vals["fault"][1]["source"]}


@tool
def get_problem_periods(start: str, end: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """When did the top run controller report a problem between two times (at most 2 hours)?
    Periods with and without its fault flag, each with the error reasons and bad children.
    """
    a, b = _window(start, end, timezone)
    vals = _problem_values(partition, a - LOOK_BACK, b)
    marks = {a}
    for segs, _ in vals.values():
        for sg in segs:
            for m in (sg.start, sg.end + series.MAX_STALENESS):
                if a < m < b:
                    marks.add(m)
    periods = []
    for m in sorted(marks):
        f, r, c = (series.value_at(vals[k][0], m) for k in ("fault", "errorReasons", "badChildren"))
        problem, why = _problem(f, r, c)
        item = {"problem": problem, "basis": why,
                "error_reasons": _reasons(r.value) if r.known else None,
                "bad_children": _flat(c.value) if c.known else None}
        if periods and all(periods[-1][k] == item[k] for k in item):
            continue
        periods.append({**item, "from": m})
    for p, nxt in zip(periods, [*periods[1:], None]):
        p["to"] = nxt["from"] if nxt else b
        p["seconds"] = round((p["to"] - p["from"]).total_seconds(), 1)
        p["from"], p["to"] = timeutil.describe(p["from"]), timeutil.describe(p["to"])
    return {"partition": partition, "available": bool(vals["fault"][0]),
            "controller": catalog.run_control(partition)[2],
            "from": timeutil.describe(a), "to": timeutil.describe(b),
            "total_periods": len(periods), "truncated": len(periods) > MAX_PERIODS,
            "periods": periods[:MAX_PERIODS],
            "cause": "the archive records which child reported an error, not why",
            "series": vals["fault"][1]["series"], "source": vals["fault"][1]["source"]}


STABLE_RULE = ("stable beams = LHC beam mode STABLE BEAMS; the stable-beams flag is used only "
               "when the beam mode is unknown")
FLAG_OLD = timedelta(days=1)


def _lhc(key: str, a, b):
    part, cls, attr, obj, _ = catalog.CONDITIONS[key]
    return _load(part, cls, attr, obj, a, b, prev=RUN_PREV)


def _stable(mode: series.At, flag: series.At, t) -> tuple[bool | None, str, list[str]]:
    """(stable beams?, basis, warnings) at one instant."""
    warn = []
    flag_says = flag.value in (1, True) if flag.known else None
    if flag.known and flag.seen and t - flag.seen > FLAG_OLD:
        warn.append(f"the stable-beams flag was last published {timeutil.describe(flag.seen)['cern_local']}, "
                    "more than a day earlier: it may be stale")
    if mode.known:
        stable = mode.value == "STABLE BEAMS"
        if flag_says is not None and flag_says != stable:
            warn.append(f"the stable-beams flag ({flag.value}) disagrees with the beam mode; "
                        "the beam mode is used")
        return stable, f"LHC beam mode was {mode.value}", warn
    if flag_says is None:
        return None, "neither the beam mode nor the stable-beams flag is known", warn
    warn.append("the beam mode is unknown; the stable-beams flag is used instead")
    return flag_says, f"beam mode unknown; stable-beams flag was {flag.value}", warn


@tool
def get_stable_beams_at(time: str, timezone: str = "") -> dict:
    """Were there stable beams in the LHC at a time? Use this for every "stable beams" question.

    Rule: stable beams = LHC beam mode STABLE BEAMS. The stable-beams flag is only a fallback
    when the beam mode is unknown (it can stay at 1 long after the beams are gone). Says nothing
    about ATLAS: whether ATLAS was running or taking data is get_state_at / get_taking_data_at.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    msegs, msrc = _lhc("beam_mode", a, b)
    fsegs, fsrc = _lhc("stable_beams", a, b)
    mode, flag = series.value_at(msegs, t, RUN_STALENESS), series.value_at(fsegs, t, RUN_STALENESS)
    stable, why, warn = _stable(mode, flag, t)
    when = timeutil.describe(t)["cern_local"]
    text = (f"It is unknown whether there were stable beams at {when}: {why}." if stable is None
            else f"{'There were' if stable else 'There were no'} stable beams at {when}: {why}.")
    return {"conclusion": text, "time": timeutil.describe(t), "available": stable is not None,
            "stable_beams": stable, "basis": why, "rule": STABLE_RULE,
            "beam_mode": {"value": mode.value, "basis": mode.reason, **_published(mode)},
            "stable_beams_flag": {"value": flag.value, "basis": flag.reason, **_published(flag)},
            "warnings": warn or None, "series": [msrc["series"], fsrc["series"]],
            "note": "LHC values are archived in partition initial, whatever partition is asked about"}


@tool
def get_stable_beams_periods(start: str, end: str, timezone: str = "") -> dict:
    """When were there stable beams between two times (at most 2 hours)? Periods with and without
    stable beams, by the LHC beam mode (flag only where the mode is unknown)."""
    a, b = _window(start, end, timezone)
    msegs, msrc = _lhc("beam_mode", a - LOOK_BACK, b)
    fsegs, fsrc = _lhc("stable_beams", a - LOOK_BACK, b)
    marks = {a}
    for sg in [*msegs, *fsegs]:
        for m in (sg.start, sg.end + RUN_STALENESS):
            if a < m < b:
                marks.add(m)
    periods = []
    for m in sorted(marks):
        stable, why, _ = _stable(series.value_at(msegs, m, RUN_STALENESS),
                                 series.value_at(fsegs, m, RUN_STALENESS), m)
        if periods and periods[-1]["stable_beams"] is stable and periods[-1]["basis"] == why:
            continue
        periods.append({"stable_beams": stable, "basis": why, "from": m})
    for p, nxt in zip(periods, [*periods[1:], None]):
        p["to"] = nxt["from"] if nxt else b
        p["seconds"] = round((p["to"] - p["from"]).total_seconds(), 1)
        p["from"], p["to"] = timeutil.describe(p["from"]), timeutil.describe(p["to"])
    return {"available": bool(msegs or fsegs), "rule": STABLE_RULE,
            "from": timeutil.describe(a), "to": timeutil.describe(b),
            "total_periods": len(periods), "truncated": len(periods) > MAX_PERIODS,
            "periods": periods[:MAX_PERIODS], "series": [msrc["series"], fsrc["series"]]}


MAX_LISTED = 100


@tool
def get_state_transitions(partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Changes of run-control state between two times (at most 2 hours apart).

    A null state means the controller was not published, so its state was unknown.
    """
    a, b = _window(start, end, timezone)
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    ch = series.changes(segs, a, b)
    return {"partition": partition, "available": bool(segs), "total": len(ch),
            "transitions": [{"time": timeutil.describe(t), "from_state": o, "to_state": n}
                            for t, o, n in ch[:MAX_LISTED]],
            "truncated": len(ch) > MAX_LISTED,
            "cause": "not recorded in the archive; a state change is not the reason for itself",
            **({} if segs else {"reason": "no_data", "detail": "no archived state in this window"}),
            **src}


@tool
def get_state_durations(partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Seconds spent in each run-control state between two times (at most 2 hours apart).

    'unknown' is time without archived information; do not count it as stopped.
    """
    a, b = _window(start, end, timezone)
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    total = series.durations(segs, a, b)
    silent = 0.0
    for i, s in enumerate(segs):
        nxt = segs[i + 1].start if i + 1 < len(segs) else b
        lo = max(s.start, a)
        # Match series.durations() cap exactly so stale periods are never double-subtracted,
        # and include trailing silent gaps on the final segment up to s.end + MAX_STALENESS.
        hi = min(nxt, b, s.end + series.MAX_STALENESS)
        if s.value == "RUNNING" and hi > lo:
            ups = [timeutil.from_millis(m) for m in pbeast.read_updates(
                src["series"], timeutil.to_seconds(lo), timeutil.to_seconds(hi) + 1)]
            seg_silent = sum((y - x).total_seconds() for x, y in series.silent_gaps(ups, lo, hi))
            silent += min(seg_silent, (hi - lo).total_seconds())
    if silent:
        deduct = min(silent, total.get("RUNNING", 0.0))
        total["RUNNING"] = max(0.0, total.get("RUNNING", 0.0) - deduct)
        total["unknown"] = total.get("unknown", 0.0) + deduct
    return {"partition": partition, "available": bool(segs),
            "seconds_per_state": total, **src}


# Run type and recording are published once per run, so an older update may still be in force.
# The search stays within the query limit: for a longer run they are reported as unknown
# rather than fetched with a massive query.
RUN_STALENESS = timeutil.MAX_WINDOW
# States before a run. The *STOPPED states are a run being stopped, so they are not listed.
NO_RUN = ("NONE", "INITIAL", "CONFIGURED", "CONNECTED")
RUN_PREV = int(RUN_STALENESS.total_seconds())


@tool
def get_run_at(partition: str, time: str, timezone: str = "") -> dict:
    """Run number, run type, recording flag and lumiblock archived at a time.

    The run-control state is checked first: values left over from an earlier run are not
    reported. `run_active` is null if the state is unknown; the values may then belong to an
    earlier run. Each value has its own availability.
    """
    t = timeutil.parse(time, timezone)
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    try:
        st, _, _ = _state_at(partition, t)
        state = st.value if st.known else None
    except PBeastError as e:
        if e.code != "not_found":
            raise
        state = None
    when = timeutil.describe(t)["cern_local"]
    if state in NO_RUN:
        return {"conclusion": f"No run was active in {partition} at {when} (state {state}).",
                "partition": partition, "time": timeutil.describe(t), "available": False,
                "run_active": False, "state": state, "reason": "no_active_run"}
    active = None if state is None else True
    text = (f"It is unknown whether a run was active in {partition} at {when}; the values may "
            "belong to an earlier run." if active is None else
            f"A run was active in {partition} at {when} (state {state}).")
    items = {}
    for key in ("run_number", "run_type", "recording_enabled", "lumiblock"):
        try:
            segs, src = _load(partition, *catalog.SERIES[key], a, b, prev=RUN_PREV)
            at = series.value_at(segs, t, RUN_STALENESS)
            items[key] = {"available": at.known, "value": at.value, "basis": at.reason,
                          **_published(at),
                          "series": src["series"]}
        except PBeastError as e:
            items[key] = e.as_dict()
    return {"conclusion": text, "partition": partition, "time": timeutil.describe(t),
            "run_active": active, "state": state,
            "available": any(i["available"] for i in items.values()), **items}


@tool
def list_known_series(name_contains: str = "") -> dict:
    """Series that get_known_series accepts by name, with their IS class/attribute/object."""
    found = {k: {"is_class": c, "attribute": a, "object": o}
             for k, (c, a, o) in catalog.SERIES.items() if name_contains.lower() in k}
    found.update({k: {"partition": p, "is_class": c, "attribute": a, "object": o, "meaning": m}
                  for k, (p, c, a, o, m) in catalog.CONDITIONS.items()
                  if name_contains.lower() in k})
    return {"available": True, "series": found,
            "note": "Names with a fixed partition (LHC, luminosity) are read from that "
                    "partition whatever partition is asked about."}


MAX_SEGMENTS = 50


def _series_reply(partition, cls, attr, obj, start, end, tz) -> dict:
    a, b = _window(start, end, tz)
    segs, src = _load(partition, cls, attr, obj, a, b)
    r = {"partition": partition, "available": bool(segs), "total_segments": len(segs),
         "truncated": len(segs) > MAX_SEGMENTS,
         "segments": [{"value": s.value, "first_published": timeutil.describe(s.start),
                       "last_published": timeutil.describe(s.end)} for s in segs[:MAX_SEGMENTS]], **src}
    if not segs:
        r.update(reason="no_data", detail="no archived values for this exact series in this "
                 "window; other names may hold the information")
    return r


@tool
def get_series(partition: str, is_class: str, attribute: str, object_name: str, start: str,
               end: str, timezone: str = "") -> dict:
    """Archived values of any attribute between two times (at most 2 hours apart).

    Consecutive equal values are merged; a null value means "not published". Use the list_*
    tools to find names. `is_class` is the IS type (RCStateInfo), not the IS server (RunCtrl).
    """
    return _series_reply(partition, is_class, attribute, object_name, start, end, timezone)


@tool
def get_known_series(name: str, partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Like get_series, for a name from list_known_series (e.g. 'lumiblock', 'beam_mode').

    LHC and luminosity names (beam_mode, stable_beams, beam_energy, lhc_message,
    fill_number, luminosity, pileup_mu) are always read from their own partition.
    """
    if name in catalog.CONDITIONS:
        part, c, a, o, meaning = catalog.CONDITIONS[name]
        return {**_series_reply(part, c, a, o, start, end, timezone), "meaning": meaning,
                **({"note": f"{name} is archived in partition {part}, not {partition}"}
                   if partition != part else {})}
    if name not in catalog.SERIES:
        raise PBeastError("unknown_series", f"{name!r} is not one of "
                          f"{sorted([*catalog.SERIES, *catalog.CONDITIONS])}")
    return _series_reply(partition, *catalog.SERIES[name], start, end, timezone)


COUNTERS = ("l1_triggers", "accepted_events", "recorded_events")


@tool
def get_counter_change(counter: str, partition: str, start: str, end: str,
                       timezone: str = "") -> dict:
    """First and last archived value of an event counter in a window (at most 2 hours).

    counter: l1_triggers, accepted_events or recorded_events. Counters restart with a run:
    if the value dropped, `change` is null because the difference would be meaningless.
    """
    if counter not in COUNTERS:
        raise PBeastError("unknown_counter", f"{counter!r} is not one of {list(COUNTERS)}")
    a, b = _window(start, end, timezone)
    segs, src = _load(partition, *catalog.SERIES[counter], a, b)
    known = [s for s in segs if s.value is not None and s.end >= a
             and isinstance(s.value, (int, float)) and not isinstance(s.value, bool)
             and math.isfinite(s.value)]
    if not known:
        raise PBeastError("no_data", "no numeric archived values in this window", src["source"])
    values = [s.value for s in known]
    reset = any(y < x for x, y in zip(values, values[1:]))
    return {"partition": partition, "available": True, "counter": counter,
            "first": {"value": values[0], "time": timeutil.describe(known[0].start)},
            "last": {"value": values[-1], "time": timeutil.describe(known[-1].end)},
            "reset_seen": reset, "change": None if reset else values[-1] - values[0], **src}


@tool
def get_rates_at(partition: str, time: str, timezone: str = "") -> dict:
    """Trigger, event-building, HLT output and storage rates, and total dead time, at a time.

    Values are the last ones archived at or before the time (see published_before). dead_time is a
    fraction: 0.018 means 1.8 %. A rate says nothing about the run state: use get_state_at.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    a, b = t - timedelta(minutes=2), t + timedelta(seconds=1)
    items = {}
    for key, unit in catalog.RATES.items():
        try:
            segs, src = _load(partition, *catalog.SERIES[key], a, b)
            at = series.value_at(segs, t)
            items[key] = {"available": at.known, "value": at.value, "unit": unit,
                          "basis": at.reason,
                          **_published(at),
                          "series": src["series"]}
        except PBeastError as e:
            items[key] = e.as_dict()
    return {"partition": partition, "time": timeutil.describe(t),
            "available": any(i["available"] for i in items.values()), **items}


@tool
def get_rate_statistics(rate: str, partition: str, start: str, end: str,
                        timezone: str = "") -> dict:
    """Minimum, maximum and time-weighted mean of a rate between two times (at most 2 hours).

    rate: l1_rate, eb_rate, hlt_output_rate, storage_rate, storage_bandwidth or dead_time.
    Time without data is left out of the mean and reported as unknown_seconds. The mean
    covers the whole period, including any part when no run was active.
    """
    if rate not in catalog.RATES:
        raise PBeastError("unknown_rate", f"{rate!r} is not one of {list(catalog.RATES)}")
    a, b = _window(start, end, timezone)
    segs, src = _load(partition, *catalog.SERIES[rate], a, b)
    st = series.statistics(segs, a, b)
    if st is None:
        raise PBeastError("no_data", "no archived values in this window", src["source"])
    return {"partition": partition, "available": True, "rate": rate,
            "unit": catalog.RATES[rate], **st, **src}


def _lhc_text(v):
    """LHC page 1 messages are HTML fragments with <br> as line breaks."""
    return tdaq.sanitize_text(v) if isinstance(v, str) else v


@tool
def get_lhc_at(time: str, timezone: str = "") -> dict:
    """LHC beam mode, stable-beams flag, beam energy, operator message, fill number, ATLAS
    luminosity and pile-up (mu) at a time.

    These are archived in partitions initial (LHC) and OLC (fill, luminosity), whatever
    partition the question is about. Each value has its own availability; a value set up to
    2 hours before the time counts as still in force. Beam mode and the stable-beams flag are
    about the LHC, not about whether ATLAS was running: use get_state_at for that.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    items = {}
    for key, (part, cls, attr, obj, meaning) in catalog.CONDITIONS.items():
        try:
            segs, src = _load(part, cls, attr, obj, a, b, prev=RUN_PREV)
            at = series.value_at(segs, t, RUN_STALENESS)
            items[key] = {"available": at.known,
                          "value": _lhc_text(at.value) if key == "lhc_message" else at.value,
                          "meaning": meaning, "basis": at.reason, **_published(at),
                          "series": src["series"]}
        except PBeastError as e:
            items[key] = e.as_dict()
    return {"time": timeutil.describe(t),
            "available": any(i["available"] for i in items.values()), **items}


MAX_CONTROLLERS = 100


@tool
def get_controllers_at(partition: str, time: str, timezone: str = "") -> dict:
    """Every run controller of a partition at a time: its state and whether it is in fault.

    For partitions with at most 100 controllers (e.g. initial, initialL1CT, OLC); for a
    large one such as ATLAS it refuses instead of making a massive query. `in_fault` lists
    controllers with fault=true; a controller with an unknown state is listed in `unknown`.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    a, b = t - timedelta(minutes=2), t + timedelta(seconds=1)
    names = pbeast.objects(partition, "RCStateInfo", "state", timeutil.to_seconds(a),
                           timeutil.to_seconds(b))
    if len(names) > MAX_CONTROLLERS:
        raise PBeastError("too_many_objects", f"{partition} has more than {MAX_CONTROLLERS} "
                          + ("run controllers; use get_problem_at for the top controller's fault "
                             "and errors, or get_state_at for its state" if MEANING else
                             "run controllers; ask about one controller or use get_state_at"))
    if not names:
        raise PBeastError("no_data", f"no run controller of {partition} was archived in the "
                          "two minutes before this time")
    found = {}
    for attr in ("state", "fault"):
        sid = pbeast.series_id(partition, "RCStateInfo", attr, "RunCtrl[.].*")
        for one in pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b),
                                      regexp=True):
            obj = one.get("tags", {}).get("object", "")
            at = series.value_at(series.segments(series.points([one])), t)
            found.setdefault(obj.removeprefix("RunCtrl."), {})[attr] = (
                at.value if at.known else None)
    states: dict = {}
    for name, v in found.items():
        states.setdefault(v.get("state") or "unknown", []).append(name)
    fault = sorted(n for n, v in found.items() if v.get("fault") in (1, True))   # archived as 0/1
    return {"partition": partition, "available": True, "time": timeutil.describe(t),
            "total": len(found), "count_per_state": {k: len(v) for k, v in states.items()},
            "in_fault": fault, "unknown": sorted(states.get("unknown", [])),
            "controllers": dict(sorted(found.items())),
            "series": f"{partition}.RCStateInfo.state|fault.RunCtrl.*"}


STREAMS = "DF.TopMIG-IS:HLT.Counters."


@tool
def get_stream_rates_at(partition: str, time: str, timezone: str = "") -> dict:
    """Storage event rate (Hz) of each data stream at a time, highest first.

    'Global' is the total of all streams and is given separately. Only streams archived in the
    two minutes before the time are listed.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    a, b = t - timedelta(minutes=2), t + timedelta(seconds=1)
    sid = pbeast.series_id(partition, "SFOngCounters", "WritingEventRate",
                           STREAMS.replace(".", "[.]") + ".*")
    rates = {}
    for one in pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b), regexp=True):
        name = one.get("tags", {}).get("object", "").removeprefix(STREAMS)
        at = series.value_at(series.segments(series.points([one])), t)
        if at.known and isinstance(at.value, (int, float)) and not isinstance(at.value, bool) and math.isfinite(at.value):
            rates[name] = at.value
    if not rates:
        raise PBeastError("no_data", "no stream rates archived at this time")
    total = rates.pop("Global", None)
    return {"partition": partition, "available": True, "time": timeutil.describe(t), "unit": "Hz",
            "total": total, "streams": dict(sorted(rates.items(), key=lambda x: -x[1])),
            "series": sid}


ROS_PREFIX = "DF.ROS."
MAX_ROS_TOP = 50


def _unpack_channels(value) -> list[int | float]:
    """Flatten P-BEAST RobinNP array datapoints ([[v0], [v1], ...]) into numeric channel values."""
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        v = item[0] if isinstance(item, list) and len(item) == 1 else item
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out.append(v)
    return out


def _ros_metric(partition: str, t, a, b, metric: str, ros_filter: str, top_n: int) -> dict:
    cls, attr, regex, is_array, unit, meaning = catalog.ROS_PANELS[metric]
    sid = pbeast.series_id(partition, cls, attr, regex)
    raw = pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b), regexp=True)
    needle = ros_filter.lower()
    matched = {}
    downsampled = False
    for one in raw:
        obj = one.get("tags", {}).get("object", "") or one.get("label", "")
        short = obj.removeprefix(ROS_PREFIX)
        if needle and needle not in short.lower():
            continue
        pts = series.points([one])
        if series.maybe_downsampled(pts):
            downsampled = True
        at = series.value_at(series.segments(pts), t)
        if at.known:
            matched[short] = at.value
    warn = ({"warning": "one or more ROS series may have been downsampled by the server"}
            if downsampled else {})
    if not matched:
        return {"available": False, "reason": "no_data",
                "detail": "no matching ROS data archived in the two minutes before this time",
                "unit": unit, "meaning": meaning, "series": sid}

    if metric == "rol_input_bandwidth":
        modules = {}
        active_rols = 0
        max_rol = 0.0
        for name, val in matched.items():
            ch = _unpack_channels(val)
            active = [x for x in ch if x > 0]
            active_rols += len(active)
            if active:
                max_rol = max(max_rol, max(active))
            modules[name] = round(sum(ch), 4)
        ranked = sorted(modules.items(), key=lambda x: (-x[1], x[0]))
        return {
            "available": True, "unit": unit, "meaning": meaning, "series": sid,
            "module_count": len(modules), "active_rol_count": active_rols,
            "total_bandwidth_mb_s": round(sum(modules.values()), 4),
            "max_rol_mb_s": round(max_rol, 4),
            "top_modules": dict(ranked[:top_n]),
            **warn,
        }

    if metric == "ros_request_rate":
        vals = {n: v for n, v in matched.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
        if not vals:
            return {"available": False, "reason": "no_data",
                    "detail": "no numeric ROS request rates archived at this time",
                    "unit": unit, "meaning": meaning, "series": sid}
        ranked = sorted(vals.items(), key=lambda x: (-x[1], x[0]))
        nums = list(vals.values())
        return {
            "available": True, "unit": unit, "meaning": meaning, "series": sid,
            "ros_count": len(vals), "zero_rate_count": sum(1 for x in nums if x == 0),
            "total_rate_hz": round(sum(nums), 3),
            "min_hz": round(min(nums), 3), "max_hz": round(max(nums), 3),
            "mean_hz": round(sum(nums) / len(nums), 3),
            "top_ros": dict(ranked[:top_n]),
            **warn,
        }

    # metric == "most_recent_l1id": filter out 0xFFFFFFFF (4294967295) inactive-channel sentinel
    active_ids: list[int] = []
    inactive_rols = 0
    mod_min: dict[str, int] = {}
    for name, val in matched.items():
        ch = _unpack_channels(val)
        good = [int(x) for x in ch if math.isfinite(x) and int(x) != catalog.L1ID_UNSET]
        inactive_rols += len(ch) - len(good)
        if good:
            active_ids.extend(good)
            mod_min[name] = min(good)
    if not active_ids:
        return {"available": False, "reason": "no_active_channels",
                "detail": "all archived ROL channels hold the unset sentinel (4294967295 / 0xFFFFFFFF)",
                "unit": unit, "meaning": meaning, "unset_sentinel": catalog.L1ID_UNSET,
                "module_count": len(matched), "inactive_rol_count": inactive_rols, "series": sid}
    lo, hi = min(active_ids), max(active_ids)
    lagging = sorted(mod_min.items(), key=lambda x: (x[1], x[0]))
    return {
        "available": True, "unit": unit, "meaning": meaning, "series": sid,
        "unset_sentinel": catalog.L1ID_UNSET,
        "module_count": len(matched), "active_module_count": len(mod_min),
        "active_rol_count": len(active_ids), "inactive_rol_count": inactive_rols,
        "min_l1id": lo, "max_l1id": hi, "spread": hi - lo,
        "lowest_l1id_modules": dict(lagging[:top_n]),
        **warn,
    }


@tool
def get_ros_at(partition: str, time: str, metric: str = "all", timezone: str = "",
               ros_filter: str = "", top_n: int = 10) -> dict:
    """ROS (Read-Out System) snapshot at a time covering the three Grafana ROS panels:
    rol_input_bandwidth (MB/s), ros_request_rate (Hz), and most_recent_l1id (uint32 L1ID).

    Pass a single `metric` name when only one is asked (faster), or 'all' for all three.
    Uses a 2-minute snapshot window. `ros_filter` filters ROS/module names by case-insensitive
    substring (e.g. 'IBL', 'ROS-FWD-AFP-00'). `top_n` (1-50) bounds how many top/lagging
    modules are listed. For most_recent_l1id, 4294967295 (0xFFFFFFFF) is the inactive-channel
    sentinel and is excluded from min/max/spread.
    """
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    if metric != "all" and metric not in catalog.ROS_PANELS:
        raise PBeastError("unknown_metric",
                          f"{metric!r} is not 'all' or one of {list(catalog.ROS_PANELS)}")
    if not 1 <= top_n <= MAX_ROS_TOP:
        raise PBeastError("bad_limit", f"top_n must be between 1 and {MAX_ROS_TOP}")
    a, b = t - timedelta(minutes=2), t + timedelta(seconds=1)
    chosen = list(catalog.ROS_PANELS) if metric == "all" else [metric]
    results = {}
    for m in chosen:
        try:
            results[m] = _ros_metric(partition, t, a, b, m, ros_filter, top_n)
        except PBeastError as e:
            results[m] = e.as_dict()
    return {
        "partition": partition, "time": timeutil.describe(t),
        "available": any(v.get("available") for v in results.values()),
        **({"ros_filter": ros_filter} if ros_filter else {}),
        **results,
    }


if not MEANING:
    for _name in MEANING_TOOLS:
        mcp.local_provider.remove_tool(_name)


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
