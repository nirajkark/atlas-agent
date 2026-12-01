"""DAQ-2: read-only MCP server for archived ATLAS TDAQ data in P-BEAST.

Run (stdio):  uv run python server.py
Environment:  PBEAST_URL, PBEAST_CA_BUNDLE
"""

import functools
import logging
from datetime import timedelta

from fastmcp import FastMCP

import catalog
import pbeast
import series
import timeutil
from errors import PBeastError

mcp = FastMCP("atlas-pbeast", instructions=(
    "Read-only access to ARCHIVED ATLAS TDAQ data (P-BEAST). Answer only from tool results. "
    "Every time needs a time zone; always state the zone in your answer. If available=false "
    "or a value is unknown, say so and why; missing data never means 'not running'."))

READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}


def tool(fn):
    """Register a read-only tool; failures become available=false with the reason."""
    @functools.wraps(fn)
    def safe(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PBeastError as e:
            return e.as_dict()
    mcp.tool(annotations=READ_ONLY)(safe)
    return safe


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
    a, b = t - LOOK_BACK, t + timedelta(minutes=look_ahead_minutes)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    timeutil.check_window(a, b)
    b = min(b, timeutil.now())
    segs, src = _load(partition, *catalog.SERIES["rc_state"], a, b)
    at = series.value_at(segs, t)
    if at.known and at.value == "RUNNING":
        # A running controller publishes about every 20 s (checked on real data); an idle one
        # may be silent for hours, so this applies to RUNNING only.
        near = pbeast.read_updates(src["series"], timeutil.to_seconds(t - series.MAX_STALENESS),
                                   timeutil.to_seconds(t + series.MAX_STALENESS) + 1)
        if not near and timeutil.now() - t > series.MAX_STALENESS:
            at = series.At(False, None, "RUNNING was archived before and after, but nothing was "
                           "published within 5 minutes of this time", at.seen, at.after)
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
            "next_running": timeutil.describe(nxt) if nxt else None, **src}


MAX_LISTED = 100


@tool
def get_state_transitions(partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Changes of run-control state between two times (at most 2 hours apart).

    A null state means the controller was not published, so its state was unknown.
    """
    a, b = _window(start, end, timezone)
    segs, src = _load(partition, *catalog.SERIES["rc_state"], a, b)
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
    segs, src = _load(partition, *catalog.SERIES["rc_state"], a, b)
    total = series.durations(segs, a, b)
    silent = 0.0
    for i, s in enumerate(segs):
        lo, hi = max(s.start, a), min(segs[i + 1].start if i + 1 < len(segs) else s.end, b)
        if s.value == "RUNNING" and hi > lo:
            ups = [timeutil.from_millis(m) for m in pbeast.read_updates(
                src["series"], timeutil.to_seconds(lo), timeutil.to_seconds(hi) + 1)]
            silent += sum((y - x).total_seconds() for x, y in series.silent_gaps(ups, lo, hi))
    if silent:
        total["RUNNING"] -= silent
        total["unknown"] = total.get("unknown", 0.0) + silent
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
        segs, _ = _load(partition, *catalog.SERIES["rc_state"], a, b)
        st = series.value_at(segs, t)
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
    return {"available": True, "series": {
        k: {"is_class": c, "attribute": a, "object": o}
        for k, (c, a, o) in catalog.SERIES.items() if name_contains.lower() in k}}


MAX_SEGMENTS = 50


def _series_reply(partition, cls, attr, obj, start, end, tz) -> dict:
    a, b = _window(start, end, tz)
    segs, src = _load(partition, cls, attr, obj, a, b)
    r = {"partition": partition, "available": bool(segs), "total_segments": len(segs),
         "truncated": len(segs) > MAX_SEGMENTS,
         "segments": [{"value": s.value, "first_published": timeutil.describe(s.start),
                       "last_published": timeutil.describe(s.end)} for s in segs[:MAX_SEGMENTS]], **src}
    if not segs:
        r.update(reason="no_data", detail="no archived values in this window")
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
    """Like get_series, for a name from list_known_series (e.g. 'lumiblock')."""
    if name not in catalog.SERIES:
        raise PBeastError("unknown_series", f"{name!r} is not one of {sorted(catalog.SERIES)}")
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
    known = [s for s in segs if s.value is not None and s.end >= a]
    if not known:
        raise PBeastError("no_data", "no archived values in this window", src["source"])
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
        if at.known:
            rates[name] = at.value
    if not rates:
        raise PBeastError("no_data", "no stream rates archived at this time")
    total = rates.pop("Global", None)
    return {"partition": partition, "available": True, "time": timeutil.describe(t), "unit": "Hz",
            "total": total, "streams": dict(sorted(rates.items(), key=lambda x: -x[1])),
            "series": sid}


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
