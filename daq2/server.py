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
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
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
        segs, _ = _load(partition, *catalog.run_control(partition), a, b)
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


def _lhc_text(v):
    """LHC page 1 messages are HTML fragments with <br> as line breaks."""
    if not isinstance(v, str):
        return v
    return " / ".join(x.strip() for x in v.replace("<br>", "\n").splitlines() if x.strip())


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
                          "run controllers; ask about one controller or use get_state_at")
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
        if at.known:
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
    for one in raw:
        obj = one.get("tags", {}).get("object", "") or one.get("label", "")
        short = obj.removeprefix(ROS_PREFIX)
        if needle and needle not in short.lower():
            continue
        at = series.value_at(series.segments(series.points([one])), t)
        if at.known:
            matched[short] = at.value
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
        }

    if metric == "ros_request_rate":
        vals = {n: v for n, v in matched.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool)}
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
        }

    # metric == "most_recent_l1id": filter out 0xFFFFFFFF (4294967295) inactive-channel sentinel
    active_ids: list[int] = []
    inactive_rols = 0
    mod_min: dict[str, int] = {}
    for name, val in matched.items():
        ch = _unpack_channels(val)
        good = [int(x) for x in ch if int(x) != catalog.L1ID_UNSET]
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


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
