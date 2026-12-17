"""DAQ-2 read-only MCP server: archived ATLAS IS data from P-BEAST.

Strictly read-only, purely factual (no unverified meaning-layer heuristics or thresholds), and
separate from DAQ-1 (live IS). Every partition-scoped tool requires `partition` explicitly (no
default to ATLAS) and validates partition and IS class names case-insensitively against P-BEAST.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from fastmcp import FastMCP
from tdaq_common import servers as common_servers
from tdaq_common import tdaq

import catalog
from errors import PBeastError
import pbeast
import series
import timeutil
import validation

mcp = FastMCP("ATLAS TDAQ DAQ-2 (Archived IS via P-BEAST)")

MAX_LIST = 100
MAX_LISTED = 100
MAX_SEGMENTS = 50
MAX_SEGMENTS_HARD = 500
MAX_CONTROLLERS = 100           # no regex query over more run controllers than this
MAX_SHOWN_NAMES = 30            # real controller names offered when asking the user to pick one
MAX_STREAMS = 50
LAST_N_MAX_CHUNKS = 6           # at most 6 readSeries calls of <= 2 h each for last_n
# prevInterval of the newest-point lookup for last_n: ONE call that returns only the last point, so
# a long reach costs one request. 30 days found nothing for ATLAS on the testbed archive, whose
# newest ATLAS data was 5 months old ("last 10 transitions" answered "no data").
LAST_N_LOOKBACK_DAYS = 365
VALUE_LOOKBACK_DAYS = 30        # value in force for run/LHC values (a run or a fill is far shorter)

LOOK_BACK = timedelta(minutes=15)
RATE_LOOK_BACK = timedelta(minutes=2)
# Run and LHC values (run number, stable-beams flag, beam energy) are archived when they change, so
# the value in force can be hours old (a run or a beam fill lasts many hours). Find it with one
# prevInterval call.
RUN_PREV = VALUE_LOOKBACK_DAYS * 86400
NO_RUN_STATES = ("NONE", "INITIAL", "CONFIGURED", "CONNECTED")

tool = common_servers.read_only_tool(mcp, PBeastError, lambda e: e.as_dict())


# ---------------------------------------------------------------- helpers

def _parallel_map(keys, fn, max_workers: int = 6) -> dict:
    keys = list(keys)
    if len(keys) <= 1:
        return {k: fn(k) for k in keys}
    buf = common_servers.query_buffer()

    def run(k):
        # Worker threads have their own thread-local query list; point it at the tool's list
        # so `-v` shows every P-BEAST query, not only those made on the calling thread.
        common_servers.bind_query_buffer(buf)
        try:
            return fn(k)
        finally:
            common_servers.bind_query_buffer(None)

    with ThreadPoolExecutor(max_workers=min(max_workers, len(keys))) as pool:
        return dict(zip(keys, pool.map(run, keys)))


def _object_name(item: dict) -> str:
    """IS object name of one series in a `readSeries` reply.

    P-BEAST names each series in `tags.object` and `label` (e.g. "RunCtrl.RootController");
    there is no `target` field. Reading `target` crashed every regexp query (KeyError).
    """
    tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
    name = tags.get("object") or item.get("label")
    if isinstance(name, str) and name:
        return name
    raise PBeastError("bad_response", "readSeries returned a series without an object name")


def _filtered(names: list[str], needle: str) -> dict:
    q = (needle or "").strip().lower()
    m = [x for x in names if q in x.lower()]
    return {
        "available": True,
        "total": len(m),
        "names": m[:MAX_LIST],
        "truncated": len(m) > MAX_LIST or len(names) >= pbeast.MAX_NAMES,
    }


def _parse_past_instant(time_str: str, tz: str) -> datetime:
    t = timeutil.parse(time_str, tz)
    if t > timeutil.now():
        raise PBeastError(
            "future_time",
            "that time is in the future; P-BEAST only holds archived past data",
        )
    return t


def _window(start: str, end: str, tz: str):
    a, b = timeutil.parse(start, tz), timeutil.parse(end, tz)
    timeutil.check_window(a, b)
    return a, min(b, timeutil.now())


def _load(partition: str, cls: str, attr: str, obj: str, a: datetime, b: datetime, prev: int = 60):
    sid = pbeast.series_id(partition, cls, attr, obj)
    pts = series.points(
        pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b), prev_seconds=prev)
    )
    meta = {
        "series": sid,
        "points": len(pts),
        "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        "queried_from": timeutil.describe(a),
        "queried_to": timeutil.describe(b),
    }
    if series.maybe_downsampled(pts):
        meta["warning"] = (
            "the server may have downsampled this series; exact change times are approximate"
        )
    return series.segments(pts), meta


def _published(at: series.At) -> dict:
    return {
        "published_before": timeutil.describe(at.seen) if at.seen else None,
        "published_after": timeutil.describe(at.after) if at.after else None,
    }


def _state_at(partition: str, t: datetime, look_ahead: timedelta = timedelta(seconds=1)):
    a, b = t - LOOK_BACK, t + look_ahead
    timeutil.check_window(a, b)
    b = min(b, timeutil.now())
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    at = series.value_at(segs, t)
    return at, segs, src


# ---------------------------------------------------------------- health & discovery

@tool
def pbeast_health(list_servers: bool = False) -> dict:
    """Check whether the P-BEAST archive service is reachable and healthy."""
    h = pbeast.health()
    r = {"available": True, "healthy": h.get("healthy")}
    if list_servers:
        r["servers"] = [s.get("name") for s in h.get("servers", [])]
    return r


@tool
def list_partitions(name_contains: str = "") -> dict:
    """List partitions archived in P-BEAST (optionally filtered by substring)."""
    return _filtered(pbeast.partitions(), name_contains)


@tool
def list_classes(partition: str, name_contains: str = "") -> dict:
    """List IS classes archived in P-BEAST for a partition (partition matched case-insensitively)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    return {"partition": part, **_filtered(pbeast.classes(part), name_contains)}


@tool
def list_attributes(partition: str, is_class: str, name_contains: str = "") -> dict:
    """List attributes archived for an IS class in a partition (both matched case-insensitively)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    cls, err = validation.resolve_class(part, is_class)
    if err is not None:
        return err
    return {"partition": part, "is_class": cls, **_filtered(pbeast.attributes(part, cls), name_contains)}


@tool
def list_objects(partition: str, is_class: str, attribute: str, start: str, end: str,
                 timezone: str = "", name_contains: str = "") -> dict:
    """List IS objects updated in `[start, end]` (max 2h)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    cls, err = validation.resolve_class(part, is_class)
    if err is not None:
        return err
    attr, err = validation.validate_required_arg(attribute, "attribute")
    if err is not None:
        return err
    a, b = _window(start, end, timezone)
    names = pbeast.objects(part, cls, attr, timeutil.to_seconds(a), timeutil.to_seconds(b))
    return {
        "partition": part,
        "is_class": cls,
        "attribute": attr,
        **_filtered(names, name_contains),
        "from": timeutil.describe(a),
        "to": timeutil.describe(b),
    }


@tool
def list_known_series(name_contains: str = "") -> dict:
    """List named series accepted by `get_series(name=...)` (with IS class, attribute, object)."""
    needle = (name_contains or "").strip().lower()
    found = {
        k: {"is_class": c, "attribute": a, "object": o}
        for k, (c, a, o) in catalog.SERIES.items()
        if needle in k
    }
    found.update({
        k: {"partition": p, "is_class": c, "attribute": a, "object": o, "meaning": m}
        for k, (p, c, a, o, m) in catalog.CONDITIONS.items()
        if needle in k
    })
    return {
        "available": True,
        "series": found,
        "note": "Entries with a fixed partition (LHC/OLC) are read from that partition.",
    }


# ---------------------------------------------------------------- raw series & counters

def _series_reply(partition: str, cls: str, attr: str, obj: str,
                  start: str, end: str, tz: str, limit: int = MAX_SEGMENTS) -> dict:
    cap = max(1, min(int(limit), MAX_SEGMENTS_HARD))
    a, b = _window(start, end, tz)
    segs, src = _load(partition, cls, attr, obj, a, b)
    r = {
        "partition": partition,
        "available": bool(segs),
        "total_segments": len(segs),
        "truncated": len(segs) > cap,
        "segments": [
            {
                "value": s.value,
                "first_published": timeutil.describe(s.start),
                "last_published": timeutil.describe(s.end),
            }
            for s in segs[:cap]
        ],
        **src,
    }
    if not segs:
        r.update(
            reason="no_data",
            detail="no archived values for this exact series in this window; other names may hold the information",
        )
    return r


@tool
def get_series(partition: str, start: str, end: str, timezone: str = "", name: str = "",
               is_class: str = "", attribute: str = "", object_name: str = "",
               limit: int = MAX_SEGMENTS) -> dict:
    """Raw archived values in `[start, end]` (max 2h; limit up to 500) of either a named series
    from `list_known_series` (`name`) or any IS attribute (`is_class`, `attribute`, `object_name`).
    Run Control attributes (fault, busy, state) of a controller: is_class='RCStateInfo',
    object_name='RunCtrl.<controller>'; for the root controller, name='rc_fault' or 'rc_state'.
    """
    sname = (name or "").strip()
    if sname:
        if sname in catalog.CONDITIONS:
            fixed_part, c, a, o, meaning = catalog.CONDITIONS[sname]
            r = _series_reply(fixed_part, c, a, o, start, end, timezone, limit)
            r["meaning"] = meaning
            if partition and partition.strip() and partition.strip().lower() != fixed_part.lower():
                r["note"] = f"{sname} is archived in partition {fixed_part}, not {partition}"
            return r
        if sname not in catalog.SERIES:
            raise PBeastError(
                "unknown_series",
                f"{sname!r} is not one of {sorted([*catalog.SERIES, *catalog.CONDITIONS])}",
            )
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return err
        return _series_reply(part, *catalog.series(sname, part), start, end, timezone, limit)

    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    cls, err = validation.resolve_class(part, is_class)
    if err is not None:
        return err
    attr, err = validation.validate_required_arg(attribute, "attribute")
    if err is not None:
        return err
    obj, err = validation.validate_required_arg(object_name, "object_name")
    if err is not None:
        return err
    return _series_reply(part, cls, attr, obj, start, end, timezone, limit)


# ---------------------------------------------------------------- Run Control state & transitions

# Incident benchmark: asked how long the RootController was in fault, a model looked for a class
# named "RunCtrl.RootController", ran out of tool calls, or guessed a duration.
HISTORY_NOTE = (
    "When fault or busy started and ended is in the archived series: get_series with name='rc_fault' "
    "for the root controller, or is_class='RCStateInfo', attribute='fault' or 'busy', "
    "object_name='RunCtrl.<controller>' (window at most 2 h)."
)

def _state_at_summary(part: str, t: datetime, at, nxt: datetime | None, look_ahead_minutes: int,
                      mode: str | None = None) -> str:
    """One plain sentence that answers "was it running at T?", including the next RUNNING entry."""
    when = timeutil.describe(t)["cern_local"]
    if not at.known:
        return f"The Run Control state of {part} at {when} is not known from the archive ({at.reason})."
    if at.value == "RUNNING":
        return (f"{part} was RUNNING in {mode} mode at {when}." if mode
                else f"{part} was RUNNING at {when} (Physics/StandBy mode unknown).")
    head = f"{part} was not running at {when} (state {at.value})"
    if nxt is not None:
        return f"{head}; it entered RUNNING at {timeutil.describe(nxt)['cern_local']}."
    return f"{head}; no change to RUNNING is archived in the following {look_ahead_minutes} minutes."


def _mode_at(part: str, t: datetime) -> dict:
    """Physics/StandBy mode of a RUNNING partition, as the Run Status page header gives it
    (`ATLAS.js` printHeader: `RunParams.Ready4Physics.ready4physics` true -> Physics, else StandBy)."""
    try:
        segs, src = _load(part, *catalog.series("ready4physics", part), t - LOOK_BACK,
                          t + timedelta(seconds=1), prev=RUN_PREV)
    except PBeastError as e:
        return {"mode": None, "mode_note": f"Ready4Physics not read ({e.code}): mode unknown"}
    at = series.value_at(segs, t)
    if not at.known:
        return {"mode": None, "mode_note": f"Ready4Physics: {at.reason}; mode unknown"}
    physics = at.value in (1, True) or str(at.value).strip().lower() in ("1", "true")
    return {"mode": "Physics" if physics else "StandBy", "ready4physics": at.value,
            "ready4physics_published": _published(at), "ready4physics_series": src["series"]}


@tool
def get_state_at(partition: str, time: str, timezone: str = "",
                 look_ahead_minutes: int = 60) -> dict:
    """Archived Run Control state of `partition` at a point in time, plus next RUNNING entry and,
    when RUNNING, the Physics/StandBy mode. Fault and busy are not part of the state: read them
    with `get_controllers_at`."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    t = _parse_past_instant(time, timezone)
    if look_ahead_minutes < 0:
        raise PBeastError("bad_window", "look_ahead_minutes must not be negative")
    at, segs, src = _state_at(part, t, timedelta(minutes=look_ahead_minutes))
    nxt = series.next_entry(segs, t, "RUNNING")
    mode = _mode_at(part, t) if at.known and at.value == "RUNNING" else {}
    return {
        "summary": _state_at_summary(part, t, at, nxt, look_ahead_minutes, mode.get("mode")),
        "partition": part,
        "available": at.known,
        "time": timeutil.describe(t),
        "state": at.value,
        "running": (at.value == "RUNNING") if at.known else None,
        **mode,
        "fault_note": ("The state does not say whether a controller was in fault or busy; "
                       "read those at one time with get_controllers_at. " + HISTORY_NOTE),
        "basis": at.reason,
        **_published(at),
        "next_running": timeutil.describe(nxt) if nxt else None,
        **src,
    }


def _newest_point_before(sid: str, before: datetime,
                         lookback_days: int = LAST_N_LOOKBACK_DAYS) -> datetime | None:
    """Find the newest archived timestamp of `sid` at or before `before` in 1 P-BEAST call."""
    end_s = timeutil.to_seconds(before)
    pts = series.points(
        pbeast.read_series(sid, max(0, end_s - 60), end_s, prev_seconds=lookback_days * 86400)
    )
    non_null = [p.time for p in pts if p.value is not None and p.time <= before]
    return max(non_null) if non_null else None


def _collect_last_n_changes(part: str, cls: str, attr: str, obj: str,
                            anchor: datetime, last_n: int,
                            max_chunks: int = LAST_N_MAX_CHUNKS) -> tuple[list[tuple], datetime, datetime, bool, dict, bool]:
    """Walk backwards from `anchor` in 2h chunks, jumping over empty archive gaps via prevInterval."""
    sid = pbeast.series_id(part, cls, attr, obj)
    collected: list[tuple] = []
    seen_keys: set[tuple] = set()
    chunk_end = anchor
    earliest_checked = anchor
    chunks_checked = 0
    last_src: dict = {}
    any_segs = False

    while len(collected) < last_n and chunks_checked < max_chunks:
        chunk_start = chunk_end - timeutil.MAX_WINDOW
        segs, src = _load(part, cls, attr, obj, chunk_start, chunk_end)
        last_src = src
        earliest_checked = chunk_start
        chunks_checked += 1
        if segs:
            any_segs = True
            new_in_chunk = series.changes(segs, chunk_start, chunk_end)
            for item in new_in_chunk:
                if item not in seen_keys:
                    seen_keys.add(item)
                    collected.append(item)
            if not new_in_chunk:
                # Constant value in this 2h window; jump back to the previous point before it.
                jumped = _newest_point_before(sid, chunk_start - timedelta(seconds=1))
                if jumped is None:
                    break
                chunk_end = jumped + timedelta(seconds=1)
            else:
                chunk_end = chunk_start
        else:
            # Jump over idle archive gap directly to the previous archived point (1 HTTP call).
            jumped = _newest_point_before(sid, chunk_start - timedelta(seconds=1))
            if jumped is None:
                break
            chunk_end = jumped + timedelta(seconds=1)

    collected.sort(key=lambda x: x[0])
    limit_reached = len(collected) < last_n and chunks_checked >= max_chunks
    return collected, earliest_checked, anchor, any_segs, last_src, limit_reached


@tool
def get_state_transitions(partition: str, start: str = "", end: str = "",
                          timezone: str = "", last_n: int | None = None) -> dict:
    """Run Control state transitions for `partition`: supports BOTH a time interval (`start`, `end`,
    max 2h) AND the last N transitions (`last_n`, either within `[start, end]` or searching back
    from `end` or the partition's own newest archived RC state).
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err

    if last_n is not None:
        if isinstance(last_n, bool) or not isinstance(last_n, int) or last_n < 1 or last_n > MAX_LISTED:
            raise PBeastError("bad_request", f"last_n must be an integer between 1 and {MAX_LISTED}")

    has_start = bool((start or "").strip())
    has_end = bool((end or "").strip())

    # Mode A: Explicit time interval [start, end] (with optional last_n slice)
    if has_start and has_end:
        a, b = _window(start, end, timezone)
        segs, src = _load(part, *catalog.run_control(part), a, b)
        ch = series.changes(segs, a, b)
        if last_n is not None:
            selected = ch[-last_n:]
            truncated = False
        else:
            selected = ch[:MAX_LISTED]
            truncated = len(ch) > MAX_LISTED
        return {
            "partition": part,
            "available": bool(segs),
            "mode": "interval_last_n" if last_n is not None else "interval",
            "total": len(ch),
            "returned": len(selected),
            **({"last_n": last_n} if last_n is not None else {}),
            "transitions": [
                {"time": timeutil.describe(t), "from_state": o, "to_state": n}
                for t, o, n in selected
            ],
            "truncated": truncated,
            "cause": "not recorded in the archive; a state change is not the reason for itself",
            **({} if segs else {"reason": "no_data", "detail": "no archived state in this window"}),
            **src,
        }

    # Mode B: Last N transitions without start (anchor on end or partition's own newest point)
    if last_n is not None and not has_start:
        cls, attr, obj = catalog.run_control(part)
        sid = pbeast.series_id(part, cls, attr, obj)
        if has_end:
            anchor = _parse_past_instant(end, timezone)
        else:
            newest = _newest_point_before(sid, timeutil.now())
            if newest is None:
                return {
                    "partition": part,
                    "available": False,
                    "reason": "no_data",
                    "detail": (
                        f"no archived state found for {sid} in the last "
                        f"{LAST_N_LOOKBACK_DAYS} days"
                    ),
                    "series": sid,
                }
            anchor = newest + timedelta(seconds=1)

        collected, searched_from, searched_to, any_segs, last_src, limit_reached = (
            _collect_last_n_changes(part, cls, attr, obj, anchor, last_n)
        )
        selected = collected[-last_n:]
        return {
            "partition": part,
            "available": any_segs,
            "mode": "last_n",
            "last_n": last_n,
            "total": len(collected),
            "returned": len(selected),
            "transitions": [
                {"time": timeutil.describe(t), "from_state": o, "to_state": n}
                for t, o, n in selected
            ],
            "searched_from": timeutil.describe(searched_from),
            "searched_to": timeutil.describe(searched_to),
            "search_limit_reached": limit_reached,
            "cause": "not recorded in the archive; a state change is not the reason for itself",
            **({} if any_segs else {"reason": "no_data", "detail": "no archived state found in search range"}),
            "series": last_src.get("series") or sid,
            "source": last_src.get("source") or f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }

    raise PBeastError(
        "bad_window",
        "provide both 'start' and 'end' (max 2h), or pass 'last_n' (optionally with 'end')",
    )


@tool
def get_rc_commands(partition: str, start: str = "", end: str = "",
                    timezone: str = "", last_n: int | None = None) -> dict:
    """Archived Run Control commands (`lastCmdName`) and FSM transitions (`lastTransitionName`)
    recorded on `partition`'s top controller (`RCStateInfo`), with timestamps.

    Supports both an interval (`start`, `end`, max 2h) and the last N commands (`last_n`).
    Note: `RCStateInfo` does NOT record who sent a command (requires Run Control logs / ERS).
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err

    if last_n is not None:
        if isinstance(last_n, bool) or not isinstance(last_n, int) or last_n < 1 or last_n > MAX_LISTED:
            raise PBeastError("bad_request", f"last_n must be an integer between 1 and {MAX_LISTED}")

    has_start = bool((start or "").strip())
    has_end = bool((end or "").strip())
    ctl_obj = "RunCtrl." + tdaq.root_controller(part)
    sender_note = (
        "P-BEAST RCStateInfo does not record who sent a command; sender identity requires "
        "Run Control logs, ERS, or Access Manager."
    )

    if has_start and has_end:
        a, b = _window(start, end, timezone)
        events = []
        any_segs = False
        series_list = []
        for kind, attr in (("transition", "lastTransitionName"), ("command", "lastCmdName")):
            segs, src = _load(part, "RCStateInfo", attr, ctl_obj, a, b)
            series_list.append(src["series"])
            if segs:
                any_segs = True
            for t, prev_val, new_val in series.changes(segs, a, b):
                if new_val:
                    events.append((t, kind, str(new_val), str(prev_val) if prev_val else None))
        events.sort(key=lambda x: x[0])
        selected = events[-last_n:] if last_n is not None else events[:MAX_LISTED]
        return {
            "partition": part,
            "controller": ctl_obj,
            "available": any_segs,
            "mode": "interval_last_n" if last_n is not None else "interval",
            "total": len(events),
            "returned": len(selected),
            "commands": [
                {"time": timeutil.describe(t), "kind": kind, "name": name, "previous": prev}
                for t, kind, name, prev in selected
            ],
            "sender_note": sender_note,
            "series": series_list,
            "queried_from": timeutil.describe(a),
            "queried_to": timeutil.describe(b),
            "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }

    if last_n is not None and not has_start:
        if has_end:
            anchor = _parse_past_instant(end, timezone)
        else:
            newest_map = _parallel_map(
                ("lastTransitionName", "lastCmdName"),
                lambda attr: _newest_point_before(
                    pbeast.series_id(part, "RCStateInfo", attr, ctl_obj), timeutil.now()
                ),
            )
            newest_times = [t for t in newest_map.values() if t is not None]
            if not newest_times:
                return {
                    "partition": part,
                    "controller": ctl_obj,
                    "available": False,
                    "reason": "no_data",
                    "detail": (
                        f"no archived RC commands or transitions found for {part} in the last "
                        f"{LAST_N_LOOKBACK_DAYS} days"
                    ),
                    "sender_note": sender_note,
                }
            anchor = max(newest_times) + timedelta(seconds=1)

        def _fetch_kind(item):
            kind, attr, chunks = item
            return kind, pbeast.series_id(part, "RCStateInfo", attr, ctl_obj), _collect_last_n_changes(
                part, "RCStateInfo", attr, ctl_obj, anchor, last_n, max_chunks=chunks
            )

        # Fetch transitions (up to LAST_N_MAX_CHUNKS) and rare non-transition commands (up to 3 chunks) in parallel.
        fetched = _parallel_map(
            (("transition", "lastTransitionName", LAST_N_MAX_CHUNKS),
             ("command", "lastCmdName", min(3, LAST_N_MAX_CHUNKS))),
            _fetch_kind,
        )
        events = []
        any_segs = False
        earliest = anchor
        series_list = []
        for _, (kind, sid, (ch, s_from, _, seg_found, _, _)) in fetched.items():
            series_list.append(sid)
            if seg_found:
                any_segs = True
            if s_from < earliest:
                earliest = s_from
            for t, prev_val, new_val in ch:
                if new_val:
                    events.append((t, kind, str(new_val), str(prev_val) if prev_val else None))

        events.sort(key=lambda x: x[0])
        selected = events[-last_n:]
        return {
            "partition": part,
            "controller": ctl_obj,
            "available": any_segs,
            "mode": "last_n",
            "last_n": last_n,
            "total": len(events),
            "returned": len(selected),
            "commands": [
                {"time": timeutil.describe(t), "kind": kind, "name": name, "previous": prev}
                for t, kind, name, prev in selected
            ],
            "searched_from": timeutil.describe(earliest),
            "searched_to": timeutil.describe(anchor),
            "sender_note": sender_note,
            "series": series_list,
            "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }

    raise PBeastError(
        "bad_window",
        "provide both 'start' and 'end' (max 2h), or pass 'last_n' (optionally with 'end')",
    )


@tool
def get_state_durations(partition: str, start: str, end: str, timezone: str = "") -> dict:
    """Seconds spent in each Run Control state in `[start, end]` (max 2h)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    a, b = _window(start, end, timezone)
    segs, src = _load(part, *catalog.run_control(part), a, b)
    total = series.durations(segs, a, b)
    return {"partition": part, "available": bool(segs), "seconds_per_state": total, **src}


@tool
def get_run_at(partition: str, time: str, timezone: str = "") -> dict:
    """Run number, run type, recording flag, and lumiblock for `partition` at a time."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    t = _parse_past_instant(time, timezone)
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)
    try:
        st, _, _ = _state_at(part, t)
        state = st.value if st.known else None
    except PBeastError as e:
        if e.code != "not_found":
            raise
        state = None

    if state in NO_RUN_STATES:
        return {
            "partition": part,
            "time": timeutil.describe(t),
            "available": False,
            "run_active": False,
            "state": state,
            "reason": "no_active_run",
        }

    def _read_run_field(key: str):
        try:
            segs, src = _load(part, *catalog.SERIES[key], a, b, prev=RUN_PREV)
            at = series.value_at(segs, t)
            return {
                "available": at.known,
                "value": at.value,
                "basis": at.reason,
                **_published(at),
                "series": src["series"],
            }
        except PBeastError as e:
            return e.as_dict()

    items = _parallel_map(
        ("run_number", "run_type", "recording_enabled", "lumiblock"), _read_run_field
    )
    return {
        "partition": part,
        "time": timeutil.describe(t),
        "run_active": None if state is None else True,
        "state": state,
        "available": any(i.get("available") for i in items.values()),
        **items,
    }


# ---------------------------------------------------------------- counters, rates, streams, controllers, LHC

@tool
def get_counter_change(counter: str, partition: str, start: str, end: str,
                       timezone: str = "") -> dict:
    """Change in a cumulative event counter (`l1_triggers`, `accepted_events`, `recorded_events`)
    in `[start, end]` (max 2h).
    """
    valid = ("l1_triggers", "accepted_events", "recorded_events")
    cname, err = validation.validate_required_arg(counter, "counter")
    if err is not None:
        return err
    if cname not in valid:
        raise PBeastError("unknown_counter", f"counter must be one of {valid}")
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    a, b = _window(start, end, timezone)
    segs, src = _load(part, *catalog.SERIES[cname], a, b)
    at_a, at_b = series.value_at(segs, a), series.value_at(segs, b)
    nums = [s.value for s in segs if isinstance(s.value, (int, float)) and not isinstance(s.value, bool)]
    resets = sum(1 for x, y in zip(nums, nums[1:]) if y < x)
    delta = (
        at_b.value - at_a.value
        if at_a.known and at_b.known and not resets
        and isinstance(at_a.value, (int, float)) and isinstance(at_b.value, (int, float))
        else None
    )
    return {
        "partition": part,
        "counter": cname,
        "available": at_a.known and at_b.known,
        "start_value": at_a.value,
        "end_value": at_b.value,
        "change": delta,
        "resets": resets,
        "note": "counter decreased in the window (new run), so end - start is not a count" if resets else None,
        **src,
    }


@tool
def get_rates_at(partition: str, time: str, timezone: str = "") -> dict:
    """Archived trigger, event-building, HLT, storage, and dead-time rates at a time."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    t = _parse_past_instant(time, timezone)
    a, b = t - RATE_LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)

    def _one(key: str):
        try:
            segs, src = _load(part, *catalog.SERIES[key], a, b)
            at = series.value_at(segs, t)
            return {
                "available": at.known,
                "value": at.value,
                "unit": catalog.RATES[key],
                "basis": at.reason,
                **_published(at),
                "series": src["series"],
            }
        except PBeastError as e:
            return e.as_dict()

    items = _parallel_map(catalog.RATES, _one)
    return {
        "partition": part,
        "time": timeutil.describe(t),
        "available": any(v.get("available") for v in items.values()),
        **items,
    }


@tool
def get_rate_statistics(rate: str, partition: str, start: str, end: str,
                        timezone: str = "") -> dict:
    """Min, max, and time-weighted mean of a named rate in `[start, end]` (max 2h)."""
    rname, err = validation.validate_required_arg(rate, "rate")
    if err is not None:
        return err
    if rname not in catalog.RATES:
        raise PBeastError("unknown_rate", f"rate must be one of {sorted(catalog.RATES)}")
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    a, b = _window(start, end, timezone)
    segs, src = _load(part, *catalog.SERIES[rname], a, b)
    stats = series.statistics(segs, a, b)
    return {
        "partition": part,
        "rate": rname,
        "unit": catalog.RATES[rname],
        "available": stats is not None,
        **(stats or {"reason": "no_data", "detail": "no archived values in this window"}),
        **src,
    }


@tool
def get_stream_rates_at(partition: str, time: str, timezone: str = "") -> dict:
    """Archived SFO recording rate (Hz) and bandwidth (B/s) per output stream at a time."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    t = _parse_past_instant(time, timezone)
    a, b = t - RATE_LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)
    prefix = "DF.TopMIG-IS:HLT.Counters."
    read_s, read_e = timeutil.to_seconds(a), timeutil.to_seconds(b)

    def _read_attr(attr: str):
        sid = pbeast.series_id(part, "SFOngCounters", attr, r"DF\.TopMIG-IS:HLT\.Counters\..*")
        out = {}
        for item in pbeast.read_series(sid, read_s, read_e, prev_seconds=60, regexp=True):
            name = _object_name(item).removeprefix(prefix)
            at = series.value_at(series.segments(series.points([item])), t)
            if at.known:
                out[name] = at.value
        return out

    fetched = _parallel_map(("WritingEventRate", "WritingDataRate"), _read_attr)
    ev, bw = fetched["WritingEventRate"], fetched["WritingDataRate"]
    rows = [
        {"stream": name, "rate_hz": ev.get(name), "bandwidth_b_s": bw.get(name)}
        for name in sorted(ev.keys() | bw.keys(), key=lambda k: -(bw.get(k) or 0))
    ]
    return {
        "partition": part,
        "time": timeutil.describe(t),
        "available": bool(rows),
        "total_streams": len(rows),
        "streams": rows[:MAX_STREAMS],
        "truncated": len(rows) > MAX_STREAMS,
        "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
    }


@tool
def get_controllers_at(partition: str, time: str, timezone: str = "", controller: str = "",
                       only_faults: bool = False, only_busy: bool = False) -> dict:
    """Archived Run Control applications of `partition` at a time (`state`, `fault`, `busy`,
    `transition_time`, `last_transition`, `current_transition`).

    Pass `controller` (an object name such as 'RootController') to read one controller. Without
    it, all controllers are read in one query, which this assistant refuses above 100 controllers.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    t = _parse_past_instant(time, timezone)
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)
    b = min(b, timeutil.now())
    read_s, read_e = timeutil.to_seconds(a), timeutil.to_seconds(b)
    attrs = ("state", "fault", "busy", "transitionTime", "lastTransitionName", "currentTransitionName")

    if (controller or "").strip():
        name, err = validation.validate_required_arg(controller, "controller")
        if err is not None:
            return err
        short = name.removeprefix("RunCtrl.")

        def _read_one(attr: str):
            segs, _ = _load(part, "RCStateInfo", attr, "RunCtrl." + short, a, b)
            at = series.value_at(segs, t)
            return {short: at.value} if at.known else {}

        fetched = _parallel_map(attrs, _read_one)
    else:
        # Count first (one cheap name lookup) and refuse a regex query over a big partition.
        names = pbeast.objects(part, "RCStateInfo", "state", read_s, read_e)
        if len(names) > MAX_CONTROLLERS:
            shown = sorted(n.removeprefix("RunCtrl.") for n in names)[:MAX_SHOWN_NAMES]
            # A list as long as the name cap was cut off by P-BEAST: the real count is higher.
            at_cap = len(names) >= pbeast.MAX_NAMES
            count = f"at least {len(names)}" if at_cap else str(len(names))
            return {
                "partition": part,
                "time": timeutil.describe(t),
                "available": False,
                "reason": "too_many_objects",
                "detail": (
                    f"{part} has {count} run controllers archived around this time. This "
                    f"assistant reads at most {MAX_CONTROLLERS} in one query (its own limit, not "
                    "the archive's). Ask the user which controller to read, offering only names "
                    "from `controller_names`, and pass it as `controller`."
                ),
                "total_controllers": len(names),
                "total_is_minimum": at_cap,
                "controller_names": shown,
                "names_truncated": len(names) > len(shown),
                "source": f"{pbeast.base_url()}/tdaq/pbeast/getObjectNames",
            }

        def _read_rc(attr: str):
            sid = pbeast.series_id(part, "RCStateInfo", attr, r"RunCtrl\..*")
            out = {}
            for item in pbeast.read_series(sid, read_s, read_e, prev_seconds=60, regexp=True):
                name = _object_name(item).removeprefix("RunCtrl.")
                at = series.value_at(series.segments(series.points([item])), t)
                if at.known:
                    out[name] = at.value
            return out

        fetched = _parallel_map(attrs, _read_rc)

    all_names = sorted(set().union(*(d.keys() for d in fetched.values())))
    rows = [
        {
            "controller": name,
            "state": fetched["state"].get(name),
            "fault": fetched["fault"].get(name),
            "busy": fetched["busy"].get(name),
            "transition_time": fetched["transitionTime"].get(name),
            "last_transition": fetched["lastTransitionName"].get(name) or None,
            "current_transition": fetched["currentTransitionName"].get(name) or None,
        }
        for name in all_names
    ]
    if not rows:
        return {
            "partition": part,
            "time": timeutil.describe(t),
            "available": False,
            "reason": "no_data",
            "detail": "no run controller values archived in the 15 minutes before this time",
            "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }
    faulted = [r for r in rows if r["fault"] is True]
    busy_rows = [r for r in rows if r["busy"] is True]
    timed = [
        r for r in rows
        if isinstance(r.get("transition_time"), (int, float))
        and not isinstance(r.get("transition_time"), bool)
    ]
    slowest = max(timed, key=lambda r: r["transition_time"]) if timed else None

    shown = rows
    if only_faults:
        shown = faulted
    elif only_busy:
        shown = busy_rows

    return {
        "partition": part,
        "time": timeutil.describe(t),
        "available": bool(rows),
        "total_controllers": len(rows),
        "faulted_count": len(faulted),
        "busy_count": len(busy_rows),
        "slowest_transition": (
            {
                "controller": slowest["controller"],
                "transition_time": slowest["transition_time"],
                "last_transition": slowest.get("last_transition"),
            }
            if slowest is not None else None
        ),
        "controllers": shown[:MAX_CONTROLLERS],
        "truncated": len(shown) > MAX_CONTROLLERS,
        "history_note": "These values hold at this one time. " + HISTORY_NOTE,
        "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
    }


@tool
def get_lhc_at(time: str, timezone: str = "") -> dict:
    """Archived LHC beam energy (GeV) and stable-beams flag from `initial` (per `ATLAS.html`/`ATLAS.js`)."""
    t = _parse_past_instant(time, timezone)
    a, b = t - LOOK_BACK, t + timedelta(seconds=1)
    timeutil.check_window(a, b)

    def _one(key: str):
        part, c, attr, o, meaning = catalog.CONDITIONS[key]
        try:
            segs, src = _load(part, c, attr, o, a, b, prev=RUN_PREV)
            at = series.value_at(segs, t)
            val = tdaq.sanitize_text(at.value, max_len=400, sep=" / ") if isinstance(at.value, str) else at.value
            return {
                "available": at.known,
                "value": val,
                "meaning": meaning,
                "basis": at.reason,
                **_published(at),
                "series": src["series"],
            }
        except PBeastError as e:
            return e.as_dict()

    items = _parallel_map(catalog.CONDITIONS, _one)
    return {
        "time": timeutil.describe(t),
        "available": any(v.get("available") for v in items.values()),
        **items,
    }


if __name__ == "__main__":
    mcp.run()
