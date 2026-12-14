"""DAQ-2: read-only MCP server for archived ATLAS TDAQ data in P-BEAST.

Run (stdio):  uv run python server.py
Environment:  PBEAST_URL, PBEAST_CA_BUNDLE, TDAQ_MEANING (on|off, default on)
"""

import functools
import logging
import math
import os
from datetime import timedelta

from fastmcp import FastMCP
from tdaq_common import glossary, servers, tdaq

import analytics
import catalog
import freshness
import pbeast
import series
import timeline
import timeutil
from errors import PBeastError

mcp = FastMCP("atlas-pbeast", instructions=(
    "Read-only access to ARCHIVED ATLAS TDAQ data (P-BEAST). Answer only from tool results. "
    "All times accept ISO-8601 with offset or timezone ('CERN'/'UTC'); windows are capped at 2 hours. "
    "Null or available=false means unknown, never 'not running'."
))

MEANING = os.environ.get("TDAQ_MEANING", "on").lower() != "off"
MEANING_TOOLS = (
    "get_taking_data_at", "get_taking_data_periods",
    "get_problem_at", "get_problem_periods",
    "get_stable_beams_at", "get_stable_beams_periods",
    "get_rate_anomalies", "get_incident_timeline",
    "summarize_period",
)

# Re-export freshness/analytics constants & cache for callers and tests.
FRESH_SEARCH = freshness.FRESH_SEARCH
FRESH_STEP = freshness.FRESH_STEP
FRESH_CACHE = freshness.FRESH_CACHE
LAG_CHECK = freshness.LAG_CHECK
_fresh = freshness._fresh
_newest = freshness._newest
_freshness = freshness._freshness
TAKING_DATA_RULE = analytics.TAKING_DATA_RULE
DIP_FRACTION = analytics.DIP_FRACTION
ANOMALY_RULE = analytics.ANOMALY_RULE
STABLE_RULE = analytics.STABLE_RULE
FLAG_OLD = analytics.FLAG_OLD
_taking = analytics.taking_data
_rate_kind = analytics.rate_kind
_scan_rates = analytics.scan_rates
_problem = analytics.problem_state
_stable = analytics.stable_beams

_base_tool = servers.read_only_tool(mcp, PBeastError, lambda e: e.as_dict())


def _add_lag(r, kwargs) -> dict:
    return freshness._add_lag(r, kwargs, freshness_fn=_freshness)


def _wrap_lag(fn):
    @functools.wraps(fn)
    def with_lag(*args, **kwargs):
        try:
            r = fn(*args, **kwargs)
        except PBeastError as e:
            r = e.as_dict()
        return _add_lag(r, kwargs)
    return with_lag


def tool(fn):
    """Read-only tool registered on mcp (always active)."""
    return _base_tool(_wrap_lag(fn))


def meaning_tool(fn):
    """Domain-meaning tool registered on mcp only when TDAQ_MEANING != 'off'
    (avoids mutating FastMCP private local_provider internals, ISS-021)."""
    wrapped = _wrap_lag(fn)
    if MEANING:
        return _base_tool(wrapped)
    return wrapped


# ---------------------------------------------------------------- freshness & discovery

@tool
def get_data_freshness(refresh: bool = False) -> dict:
    """Newest archived timestamp and lag behind now (cached 10 min; refresh=true skips cache)."""
    return _freshness(refresh)


@tool
def pbeast_health(list_servers: bool = False) -> dict:
    """Is the P-BEAST archive service reachable and healthy?"""
    h = pbeast.health()
    r = {"available": True, "healthy": h.get("healthy")}
    if list_servers:
        r["servers"] = [s.get("name") for s in h.get("servers", [])]
    return r


MAX_LIST = 100


def _filtered(names: list[str], needle: str) -> dict:
    m = [x for x in names if needle.lower() in x.lower()]
    return {"available": True, "total": len(m), "names": m[:MAX_LIST],
            "truncated": len(m) > MAX_LIST or len(names) >= pbeast.MAX_NAMES}


@tool
def list_partitions(name_contains: str = "") -> dict:
    """Partitions archived in P-BEAST (e.g. ATLAS, initial)."""
    return _filtered(pbeast.partitions(), name_contains)


@tool
def list_classes(partition: str, name_contains: str = "") -> dict:
    """IS classes archived for a partition (e.g. RCStateInfo)."""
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
    """Objects updated in a window (max 2h)."""
    a, b = _window(start, end, timezone)
    names = pbeast.objects(partition, is_class, attribute, timeutil.to_seconds(a),
                           timeutil.to_seconds(b))
    return {**_filtered(names, name_contains), "from": timeutil.describe(a),
            "to": timeutil.describe(b)}


# ---------------------------------------------------------------- shared series loaders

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
    return {"published_before": timeutil.describe(at.seen) if at.seen else None,
            "published_after": timeutil.describe(at.after) if at.after else None}


LOOK_BACK = timedelta(minutes=15)
RATE_LOOK_BACK = timedelta(minutes=2)
RUN_STALENESS = timeutil.MAX_WINDOW
NO_RUN = ("NONE", "INITIAL", "CONFIGURED", "CONNECTED")
RUN_PREV = int(RUN_STALENESS.total_seconds())


def _state_at(partition: str, t, look_ahead: timedelta = timedelta(seconds=1)):
    """(At, segments, provenance) of top controller state at t, with RUNNING heartbeat check."""
    a, b = t - LOOK_BACK, t + look_ahead
    timeutil.check_window(a, b)
    b = min(b, timeutil.now())
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    at = series.value_at(segs, t)
    if at.known and at.value == "RUNNING":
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


# ---------------------------------------------------------------- state & taking data

@tool
def get_state_at(partition: str, time: str, timezone: str = "",
                 look_ahead_minutes: int = 60) -> dict:
    """Archived Run Control state at a time and when it next entered RUNNING (running=null if unknown)."""
    t = analytics.parse_past_instant(time, timezone)
    if look_ahead_minutes < 0:
        raise PBeastError("bad_window", "look_ahead_minutes must not be negative")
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


@meaning_tool
def get_taking_data_at(time: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Was ATLAS taking data at a time? Rule: Run Control RUNNING AND L1 rate > 0.
    For LHC beams use get_stable_beams_at / get_lhc_at."""
    t = analytics.parse_past_instant(time, timezone)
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


@meaning_tool
def get_taking_data_periods(start: str, end: str, timezone: str = "",
                            partition: str = "ATLAS") -> dict:
    """Periods of taking data (RUNNING and L1 rate > 0), not taking data, and unknown (max 2h)."""
    a, b = _window(start, end, timezone)
    ssegs, src = _load(partition, *catalog.run_control(partition), a - LOOK_BACK, b)
    rsegs, rsrc = _load(partition, *catalog.SERIES["l1_rate"], a - RATE_LOOK_BACK, b)
    periods = []
    for m in analytics.sweep_marks([ssegs, rsegs], a, b):
        taking, why = _taking(series.value_at(ssegs, m), series.value_at(rsegs, m))
        if periods and periods[-1]["taking_data"] is taking and periods[-1]["basis"] == why:
            continue
        if periods and periods[-1]["taking_data"] is taking and taking is True:
            continue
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


# ---------------------------------------------------------------- anomalies & incident timeline

MAX_ANOMALIES = 30


@meaning_tool
def get_rate_anomalies(start: str, end: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Find L1 rate anomalies during RUNNING: zero rate, dips (<10% of RUNNING median), or missing rate."""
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
    when = f"between {timeutil.describe(a)['cern_local']} and {timeutil.describe(b)['cern_local']}"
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


TIMELINE_RULE = ("events from run state, fault flag, error reasons, L1 rate anomalies, LHC beam "
                 "mode, recorded stop reason and run number, in time order; order does not show cause")


@meaning_tool
def get_incident_timeline(start: str, end: str, timezone: str = "",
                          partition: str = "ATLAS") -> dict:
    """Chronological timeline of RC state, faults, errors, L1 anomalies, LHC beam, recorded stop
    reason, and run number (max 2h). Order never proves cause; quote recorded stop_reason as recorded."""
    a, b = _window(start, end, timezone)
    who = catalog.run_control(partition)[2]
    ssegs, src = _load(partition, *catalog.run_control(partition), a - LOOK_BACK, b)
    events = timeline.state_events(ssegs, a, b)

    tasks = {
        "fault flag": (
            lambda: _load(partition, *catalog.run_control(partition, "fault"), a - LOOK_BACK, b)[0],
            lambda g: timeline.fault_events(g, a, b, who),
        ),
        "error reasons": (
            lambda: _load(partition, *catalog.run_control(partition, "errorReasons"), a - LOOK_BACK, b)[0],
            lambda g: timeline.error_events(g, a, b, who),
        ),
        "LHC beam mode": (
            lambda: _lhc("beam_mode", a - LOOK_BACK, b)[0],
            lambda g: timeline.beam_events(g, a, b),
        ),
        "stop reason": (
            lambda: [
                _load(partition, "StopWhileBeamInfo", attr, "RunParams.StopWhileBeam", a, b, prev=0)[0]
                for attr in ("reasonString", "causedByString")
            ],
            lambda g: timeline.stop_reason_events(*g, a, b),
        ),
        "run number": (
            lambda: _load(partition, *catalog.SERIES["run_number"], a - LOOK_BACK, b, prev=RUN_PREV)[0],
            lambda g: timeline.run_events(g, a, b),
        ),
        "L1 rate": (
            lambda: _load(partition, *catalog.SERIES["l1_rate"], a - RATE_LOOK_BACK, b)[0],
            lambda rsegs: _rate_timeline_events(ssegs, rsegs, a, b),
        ),
    }

    def _run_task(name: str):
        read_fn, to_events = tasks[name]
        try:
            return True, to_events(read_fn())
        except PBeastError as e:
            return False, {"source": name, "reason": e.code, "detail": e.detail}

    results = analytics.parallel_map(tasks.keys(), _run_task)
    unavailable = []
    for name in tasks:
        ok, payload = results[name]
        if ok:
            events += payload
        else:
            unavailable.append(payload)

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
    g_url = analytics.grafana_url(a, b, partition)
    return {"conclusion": text, "partition": partition, "available": bool(ssegs),
            "rule": TIMELINE_RULE,
            "from": timeutil.describe(a), "to": timeutil.describe(b),
            "counts": timeline.counts(events), "events": [timeline.as_dict(e) for e in kept],
            "left_out": left, "unavailable": unavailable,
            **({"grafana_url": g_url} if g_url else {}),
            "source": src["source"], "cause": "not recorded in the archive"}


@meaning_tool
def summarize_period(start: str, end: str, timezone: str = "",
                     partition: str = "ATLAS") -> dict:
    """Shift handover summary over a bounded window (max 2h, upgrade-plan.md A4): runs seen,
    seconds per Run Control state, fault/error counts, L1 rate anomalies, LHC beam modes,
    recorded stop reasons, and optional Grafana deep-link (when GRAFANA_URL is set).
    Observational only: never states unrecorded causes."""
    a, b = _window(start, end, timezone)
    tl_fn = getattr(get_incident_timeline, "fn", get_incident_timeline)
    dur_fn = getattr(get_state_durations, "fn", get_state_durations)
    tl = tl_fn(start=start, end=end, timezone=timezone, partition=partition)
    if not tl.get("available") and tl.get("reason"):
        return tl
    dur = dur_fn(partition=partition, start=start, end=end, timezone=timezone)
    if not dur.get("available") and dur.get("reason") and not tl.get("available"):
        return dur

    events = tl.get("events") or []
    runs = sorted({
        v for e in events if e.get("kind") == "run"
        for v in (e.get("from"), e.get("to")) if v is not None
    })
    if not runs:
        try:
            rsegs, _ = _load(partition, *catalog.SERIES["run_number"], a - LOOK_BACK, b, prev=RUN_PREV)
            in_win = {s.value for s in rsegs if s.value is not None and s.end >= a and s.start <= b}
            at_a = series.value_at(rsegs, a, RUN_STALENESS)
            if at_a.known and at_a.value is not None:
                in_win.add(at_a.value)
            runs = sorted(in_win)
        except PBeastError:
            pass
    beam_modes = list(dict.fromkeys(
        v for e in events if e.get("kind") == "beam"
        for v in (e.get("from"), e.get("to")) if isinstance(v, str) and v
    ))
    if not beam_modes:
        try:
            msegs, _ = _lhc("beam_mode", a - LOOK_BACK, b)
            at_a = series.value_at(msegs, a, RUN_STALENESS)
            if at_a.known and isinstance(at_a.value, str) and at_a.value:
                beam_modes = [at_a.value]
        except PBeastError:
            pass
    stop_reasons = [
        {"time": e.get("time"), "reason": e.get("reason"), "caused_by": e.get("caused_by"),
         "text": e.get("text")}
        for e in events if e.get("kind") == "stop_reason"
    ]
    anomalies = [e for e in events if e.get("kind") == "rate"]
    fault_events = [e for e in events if e.get("kind") in ("fault", "error")]
    secs = dur.get("seconds_per_state") or {}
    running_s = round(float(secs.get("RUNNING", 0.0)), 1)
    window_s = round((b - a).total_seconds(), 1)

    when = f"{timeutil.describe(a)['cern_local']} to {timeutil.describe(b)['cern_local']}"
    if not tl.get("available"):
        conclusion = f"Unknown summary for {partition} ({when}): no run state archived in this window."
    else:
        parts = [f"{partition} ({when}): RUNNING for {running_s:.0f}s of {window_s:.0f}s"]
        if runs:
            parts.append("runs " + ", ".join(str(r) for r in runs))
        parts.append(f"{len(fault_events)} fault/error event(s)")
        parts.append(f"{len(anomalies)} rate anomaly event(s)")
        if stop_reasons:
            parts.append("recorded stop reason(s): " + "; ".join(
                str(sr.get("reason") or sr.get("text") or "?") for sr in stop_reasons))
        conclusion = "; ".join(parts) + "."

    g_url = tl.get("grafana_url") or analytics.grafana_url(a, b, partition)
    return {
        "conclusion": conclusion,
        "partition": partition,
        "available": bool(tl.get("available")),
        **({} if tl.get("available") else {"reason": "no_data"}),
        "from": timeutil.describe(a),
        "to": timeutil.describe(b),
        "window_seconds": window_s,
        "running_seconds": running_s,
        "seconds_per_state": secs,
        "runs": runs,
        "beam_modes": beam_modes,
        "stop_reasons": stop_reasons,
        "counts": tl.get("counts") or {},
        "anomaly_count": len(anomalies),
        "anomalies": anomalies,
        "fault_event_count": len(fault_events),
        "fault_events": fault_events[:20],
        "timeline_summary": tl.get("conclusion"),
        **({"grafana_url": g_url} if g_url else {}),
        "unavailable": tl.get("unavailable") or [],
        "source": tl.get("source") or dur.get("source"),
        "cause": "not recorded in the archive",
    }


def _rate_timeline_events(ssegs, rsegs, a, b):
    found, median, _ = _scan_rates(ssegs, rsegs, a, b)
    return timeline.rate_events(found, b, median * DIP_FRACTION if median else None)


# ---------------------------------------------------------------- problem / faults

MAX_REASONS = 20


def _flat(v) -> list[str]:
    return timeline.flat(v)


def _reasons(v) -> list[dict]:
    return [timeline.reason(r) for r in _flat(v)[:MAX_REASONS]]


def _problem_values(partition: str, a, b) -> dict:
    return analytics.parallel_map(
        ("fault", "errorReasons", "badChildren"),
        lambda attr: _load(partition, *catalog.run_control(partition, attr), a, b),
    )


@meaning_tool
def get_problem_at(time: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Did the top Run Controller report a fault/error at a time? (Run state alone is not a fault.)"""
    t = analytics.parse_past_instant(time, timezone)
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


@meaning_tool
def get_problem_periods(start: str, end: str, timezone: str = "", partition: str = "ATLAS") -> dict:
    """Periods with/without top Run Controller fault flag, error reasons, and bad children (max 2h)."""
    a, b = _window(start, end, timezone)
    vals = _problem_values(partition, a - LOOK_BACK, b)
    periods = []
    for m in analytics.sweep_marks([v[0] for v in vals.values()], a, b):
        f, r, c = (series.value_at(vals[k][0], m) for k in ("fault", "errorReasons", "badChildren"))
        problem, why = _problem(f, r, c)
        item = {"problem": problem, "basis": why,
                "error_reasons": _reasons(r.value) if r.known else None,
                "bad_children": [tdaq.sanitize_text(n, max_len=120) for n in _flat(c.value)] if c.known else None}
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


# ---------------------------------------------------------------- stable beams & LHC

def _lhc(key: str, a, b):
    part, cls, attr, obj, _ = catalog.CONDITIONS[key]
    return _load(part, cls, attr, obj, a, b, prev=RUN_PREV)


@meaning_tool
def get_stable_beams_at(time: str, timezone: str = "") -> dict:
    """Were there LHC stable beams at a time? Rule: LHC beam mode STABLE BEAMS (flag fallback only)."""
    t = analytics.parse_past_instant(time, timezone)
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


@meaning_tool
def get_stable_beams_periods(start: str, end: str, timezone: str = "") -> dict:
    """Periods with/without LHC stable beams by LHC beam mode (max 2h)."""
    a, b = _window(start, end, timezone)
    msegs, msrc = _lhc("beam_mode", a - LOOK_BACK, b)
    fsegs, fsrc = _lhc("stable_beams", a - LOOK_BACK, b)
    periods = []
    for m in analytics.sweep_marks([msegs, fsegs], a, b, staleness=RUN_STALENESS):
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


# ---------------------------------------------------------------- transitions, durations & runs

MAX_LISTED = 100


@tool
def get_state_transitions(partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Run Control state transitions in a window (max 2h; null = not published/unknown)."""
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
    """Seconds spent in each Run Control state in a window (max 2h; 'unknown' = no archived info)."""
    a, b = _window(start, end, timezone)
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    total = series.durations(segs, a, b)
    silent = 0.0
    for i, s in enumerate(segs):
        nxt = segs[i + 1].start if i + 1 < len(segs) else b
        lo = max(s.start, a)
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


@tool
def get_run_at(partition: str, time: str, timezone: str = "") -> dict:
    """Run number, run type, recording flag, and lumiblock at a time (checks RC state first)."""
    t = analytics.parse_past_instant(time, timezone)
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)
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

    def _read_run_field(key: str):
        try:
            segs, src = _load(partition, *catalog.SERIES[key], a, b, prev=RUN_PREV)
            at = series.value_at(segs, t, RUN_STALENESS)
            return {"available": at.known, "value": at.value, "basis": at.reason,
                    **_published(at), "series": src["series"]}
        except PBeastError as e:
            return e.as_dict()

    items = analytics.parallel_map(("run_number", "run_type", "recording_enabled", "lumiblock"),
                                   _read_run_field)
    return {"conclusion": text, "partition": partition, "time": timeutil.describe(t),
            "run_active": active, "state": state,
            "available": any(i["available"] for i in items.values()), **items}


# ---------------------------------------------------------------- raw series & counters

@tool
def list_known_series(name_contains: str = "") -> dict:
    """Named series accepted by get_known_series (with IS class/attribute/object)."""
    found = {k: {"is_class": c, "attribute": a, "object": o}
             for k, (c, a, o) in catalog.SERIES.items() if name_contains.lower() in k}
    found.update({k: {"partition": p, "is_class": c, "attribute": a, "object": o, "meaning": m}
                  for k, (p, c, a, o, m) in catalog.CONDITIONS.items()
                  if name_contains.lower() in k})
    return {"available": True, "series": found,
            "note": "Names with a fixed partition (LHC, luminosity) are read from that "
                    "partition whatever partition is asked about."}


MAX_SEGMENTS = 50
MAX_SEGMENTS_HARD = 500


def _series_reply(partition, cls, attr, obj, start, end, tz, limit: int = MAX_SEGMENTS) -> dict:
    cap = max(1, min(limit, MAX_SEGMENTS_HARD))
    a, b = _window(start, end, tz)
    segs, src = _load(partition, cls, attr, obj, a, b)
    r = {"partition": partition, "available": bool(segs), "total_segments": len(segs),
         "truncated": len(segs) > cap,
         "segments": [{"value": s.value, "first_published": timeutil.describe(s.start),
                       "last_published": timeutil.describe(s.end)} for s in segs[:cap]], **src}
    if not segs:
        r.update(reason="no_data", detail="no archived values for this exact series in this "
                 "window; other names may hold the information")
    return r


@tool
def get_series(partition: str, is_class: str, attribute: str, object_name: str, start: str,
               end: str, timezone: str = "", limit: int = MAX_SEGMENTS) -> dict:
    """Raw archived values of any IS attribute in a window (max 2h; is_class is IS type; limit up to 500)."""
    return _series_reply(partition, is_class, attribute, object_name, start, end, timezone, limit)


@tool
def get_known_series(name: str, partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Archived values of a named series from list_known_series (max 2h)."""
    if name in catalog.CONDITIONS:
        part, c, a, o, meaning = catalog.CONDITIONS[name]
        return {**_series_reply(part, c, a, o, start, end, timezone), "meaning": meaning,
                **({"note": f"{name} is archived in partition {part}, not {partition}"}
                   if partition != part else {})}
    if name not in catalog.SERIES:
        raise PBeastError("unknown_series", f"{name!r} is not one of "
                          f"{sorted([*catalog.SERIES, *catalog.CONDITIONS])}")
    return _series_reply(partition, *catalog.series(name, partition), start, end, timezone)


COUNTERS = ("l1_triggers", "accepted_events", "recorded_events")


@tool
def get_counter_change(counter: str, partition: str, start: str, end: str,
                       timezone: str = "") -> dict:
    """First/last value and delta of an event counter in a window (change=null if counter reset)."""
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


# ---------------------------------------------------------------- rates, LHC, controllers & ROS

@tool
def get_rates_at(partition: str, time: str, timezone: str = "") -> dict:
    """L1, EB, HLT output, storage rates/bandwidth, and dead_time (fraction 0-1) at a time."""
    t = analytics.parse_past_instant(time, timezone)
    a, b = t - RATE_LOOK_BACK, t + timedelta(seconds=1)

    def _read_rate(name: str):
        try:
            segs, src = _load(partition, *catalog.SERIES[name], a, b)
            at = series.value_at(segs, t)
            return {"available": at.known, "value": at.value, "unit": catalog.RATES[name],
                    "basis": at.reason, **_published(at), "series": src["series"]}
        except PBeastError as e:
            return e.as_dict()

    items = analytics.parallel_map(catalog.RATES.keys(), _read_rate)
    return {"partition": partition, "time": timeutil.describe(t),
            "available": any(i["available"] for i in items.values()), **items}


@tool
def get_rate_statistics(rate: str, partition: str, start: str, end: str,
                        timezone: str = "") -> dict:
    """Min, max, and time-weighted mean of a rate from RATES in a window (max 2h)."""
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
    return tdaq.sanitize_text(v) if isinstance(v, str) else v


@tool
def get_lhc_at(time: str, timezone: str = "") -> dict:
    """LHC beam mode, stable-beams flag, beam energy, operator message, fill, luminosity, and mu."""
    t = analytics.parse_past_instant(time, timezone)
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)

    def _read_cond(key: str):
        part, cls, attr, obj, meaning = catalog.CONDITIONS[key]
        try:
            segs, src = _load(part, cls, attr, obj, a, b, prev=RUN_PREV)
            at = series.value_at(segs, t, RUN_STALENESS)
            return {"available": at.known,
                    "value": _lhc_text(at.value) if key == "lhc_message" else at.value,
                    "meaning": meaning, "basis": at.reason, **_published(at),
                    "series": src["series"]}
        except PBeastError as e:
            return e.as_dict()

    items = analytics.parallel_map(catalog.CONDITIONS.keys(), _read_cond)
    return {"time": timeutil.describe(t),
            "available": any(i["available"] for i in items.values()), **items}


MAX_CONTROLLERS = 100


@tool
def get_controllers_at(partition: str, time: str, timezone: str = "",
                       controller: str = "") -> dict:
    """Run controllers of a partition (<=100 controllers, or pass `controller` e.g. 'RootController'
    to read a single controller's state/fault/errors on large partitions such as ATLAS)."""
    t = analytics.parse_past_instant(time, timezone)
    a, b = t - timedelta(minutes=2), t + timedelta(seconds=1)
    if controller:
        ctl_obj = controller if controller.startswith("RunCtrl.") else f"RunCtrl.{controller}"
        out = {}
        for attr in ("state", "fault", "errorReasons", "badChildren"):
            segs, _ = _load(partition, "RCStateInfo", attr, ctl_obj, a, b)
            at = series.value_at(segs, t)
            out[attr] = at.value if at.known else None
        short = ctl_obj.removeprefix("RunCtrl.")
        return {"partition": partition, "available": any(v is not None for v in out.values()),
                "time": timeutil.describe(t), "total": 1,
                "in_fault": [short] if out.get("fault") in (1, True) else [],
                "controllers": {short: out},
                "series": f"{partition}.RCStateInfo.state|fault.{ctl_obj}"}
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
            obj = one.get("tags", {}).get("object", "").removeprefix("RunCtrl.")
            at = series.value_at(series.segments(series.points([one])), t)
            found.setdefault(obj, {})[attr] = at.value if at.known else None
    states: dict = {}
    for name, v in found.items():
        states.setdefault(v.get("state") or "unknown", []).append(name)
    fault = sorted(n for n, v in found.items() if v.get("fault") in (1, True))
    return {"partition": partition, "available": True, "time": timeutil.describe(t),
            "total": len(found), "count_per_state": {k: len(v) for k, v in states.items()},
            "in_fault": fault, "unknown": sorted(states.get("unknown", [])),
            "controllers": dict(sorted(found.items())),
            "series": f"{partition}.RCStateInfo.state|fault.RunCtrl.*"}


STREAMS = "DF.TopMIG-IS:HLT.Counters."


@tool
def get_stream_rates_at(partition: str, time: str, timezone: str = "") -> dict:
    """Storage event rate (Hz) per data stream at a time (highest first; 'Global' separate)."""
    t = analytics.parse_past_instant(time, timezone)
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
            "top_modules": dict(ranked[:top_n]), **warn,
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
            "top_ros": dict(ranked[:top_n]), **warn,
        }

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
        "lowest_l1id_modules": dict(lagging[:top_n]), **warn,
    }


@tool
def get_ros_at(partition: str, time: str, metric: str = "all", timezone: str = "",
               ros_filter: str = "", top_n: int = 10) -> dict:
    """ROS snapshot: rol_input_bandwidth (MB/s), ros_request_rate (Hz), most_recent_l1id (or 'all').
    Filters by substring `ros_filter`; `top_n` in 1-50; excludes 4294967295 (0xFFFFFFFF) unset L1ID."""
    t = analytics.parse_past_instant(time, timezone)
    if metric != "all" and metric not in catalog.ROS_PANELS:
        raise PBeastError("unknown_metric",
                          f"{metric!r} is not 'all' or one of {list(catalog.ROS_PANELS)}")
    if not 1 <= top_n <= MAX_ROS_TOP:
        raise PBeastError("bad_limit", f"top_n must be between 1 and {MAX_ROS_TOP}")
    a, b = t - timedelta(minutes=2), t + timedelta(seconds=1)
    chosen = list(catalog.ROS_PANELS) if metric == "all" else [metric]

    def _run_ros(m: str):
        try:
            return _ros_metric(partition, t, a, b, m, ros_filter, top_n)
        except PBeastError as e:
            return e.as_dict()

    results = analytics.parallel_map(chosen, _run_ros)
    return {
        "partition": partition, "time": timeutil.describe(t),
        "available": any(v.get("available") for v in results.values()),
        **({"ros_filter": ros_filter} if ros_filter else {}),
        **results,
    }


@tool
def explain_tdaq_term(term: str = "") -> dict:
    """Disambiguate overloaded ATLAS TDAQ operational terms (running, taking_data, fault, busy,
    enabled, stopped, absent, live_fraction, beam_dump, ready4physics, stale, l1id_unset).

    Leave `term` empty to list all glossary terms.
    """
    return glossary.lookup(term)


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
