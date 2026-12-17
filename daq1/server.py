"""DAQ-1 read-only MCP server: current ATLAS Information Service (IS) data via Webis.

This server is strictly read-only, TDAQ-release agnostic (depends only on the Webis instance
pointed to by WEBIS_URL), and does NOT involve PMG.

Every partition-scoped tool validates `partition` (and `server`, where applicable) against live
Webis listings ignoring case, and refuses empty or placeholder arguments before querying objects.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
import re
from zoneinfo import ZoneInfo

from fastmcp import FastMCP
from tdaq_common import servers as common_servers
from tdaq_common import tdaq

import validation
import webis

mcp = FastMCP("ATLAS TDAQ DAQ-1 (Live IS via Webis)")

TZ_NOTE = "local time of the Webis server (not converted)"
WEBIS_TZ = os.environ.get("WEBIS_TZ", "Europe/Zurich")
MAX_PARTITIONS_CHECKED = 50
MAX_STR = 300
MAX_LIST = 20


def _error_dict(err: webis.WebisError) -> dict:
    return {
        "available": False,
        "reason": err.code,
        "detail": err.description,
        "source": err.url,
    }


tool = common_servers.read_only_tool(mcp, webis.WebisError, _error_dict)


# ---------------------------------------------------------------- helpers

def _parse_is_time(value) -> datetime | None:
    """Naive datetime of an IS timestamp ('D/M/YY HH:MM:SS[.us]'), or None if unreadable."""
    for fmt in ("%d/%m/%y %H:%M:%S.%f", "%d/%m/%y %H:%M:%S"):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except ValueError:
            continue
    return None


def is_time(value):
    """Return the IS timestamp string, or None when IS holds its "unset" value.

    IS writes an unset time as epoch 0 in the Webis host's local time, e.g. `1/1/70 01:00:00`
    (no leading zeros), so the date is checked after parsing rather than by string prefix.
    """
    if not value:
        return None
    dt = _parse_is_time(value)
    if dt is not None and (dt.year, dt.month, dt.day) == (1970, 1, 1):
        return None
    return value


def is_instant(value) -> dict | None:
    """Format an IS timestamp ('DD/MM/YY HH:MM:SS[.us]') in both CERN local time and UTC."""
    value = is_time(value)
    if not value:
        return None
    dt = _parse_is_time(value)
    if dt is None:
        return None
    return tdaq.describe(dt.replace(tzinfo=ZoneInfo(WEBIS_TZ)))


def _transition_unit(obj: dict, value) -> dict:
    """Unit of RCStateInfo.transitionTime, read from the attribute's own IS description.

    IS describes it as "Time taken by the last transition in milliseconds"; the raw number alone
    led the model to write "2177 s" for 2.177 s. If the description names no unit, say so.
    """
    descr = ((obj.get("descriptions") or {}).get("transitionTime") or "").lower()
    unit = "ms" if "millisecond" in descr else "s" if re.search(r"\bseconds?\b", descr) else None
    if unit is None:
        return {"transition_time_unit": "not stated by IS: give the raw number without a unit"}
    out = {"transition_time_unit": unit}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        out["transition_time_seconds"] = round(value / 1000, 3) if unit == "ms" else value
    return out


def hhmmss(seconds: int) -> str:
    sign = "-" if seconds < 0 else ""
    s = abs(int(seconds))
    return f"{sign}{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _missing_attribute(partition: str, obj: dict, attr: str) -> dict:
    return {
        "partition": partition,
        "available": False,
        "reason": "missing_attribute",
        "detail": f"{obj['name']} has no '{attr}'",
        "source": obj["source"],
    }


def _read_value(partition: str, server: str, obj: str, attr: str) -> dict:
    try:
        o = webis.get_object(partition, server, obj)
    except webis.WebisError as e:
        return _error_dict(e)
    if attr not in o["attributes"]:
        r = _missing_attribute(partition, o, attr)
        r.pop("partition", None)
        return r
    return {
        "available": True,
        "value": o["attributes"][attr],
        "is_updated": o["updated"],
        "is_updated_time": is_instant(o["updated"]),
        "source": o["source"],
    }


def _trim(v):
    if isinstance(v, str):
        return tdaq.sanitize_text(v, max_len=MAX_STR, sep=" ")
    if isinstance(v, list):
        items = [_trim(x) for x in v[:MAX_LIST]]
        return items + [f"... [truncated, {len(v)} items]"] if len(v) > MAX_LIST else items
    return v


# ---------------------------------------------------------------- IS discovery

def _partition_state_summary(partition: str) -> dict:
    ctl = tdaq.root_controller(partition)
    try:
        obj = webis.get_object(partition, "RunCtrl", ctl)
    except webis.WebisError as e:
        return {
            "partition": partition,
            "available": False,
            "state": None,
            "running": None,
            "reason": e.code,
            "detail": e.description,
        }
    attrs = obj["attributes"]
    state = attrs.get("state")
    if not state:
        return {
            "partition": partition,
            "available": False,
            "state": None,
            "running": None,
            "reason": "missing_attribute",
            "detail": f"{obj['name']} has no 'state'",
        }
    return {
        "partition": partition,
        "available": True,
        "state": state,
        "running": state == "RUNNING",
        "fault": attrs.get("fault"),
        "busy": attrs.get("busy"),
        "controller": ctl,
        "is_updated": obj["updated"],
        "is_updated_time": is_instant(obj["updated"]),
        "source": obj["source"],
    }


@tool
def list_partitions(name_contains: str = "", include_states: bool = False) -> dict:
    """List all TDAQ partitions currently known to IS/IPC (optionally filtered by substring).

    Set `include_states=true` to also fetch each matching partition's Run Control state in
    parallel in one tool call (up to 50 partitions).
    """
    names = webis.list_partitions()
    needle = (name_contains or "").strip().lower()
    matched = [n for n in names if needle in n.lower()]
    note = "A partition absent from this list is not currently present in IS."
    if not include_states:
        return {"available": True, "partitions": matched, "total": len(matched), "note": note}

    checked = matched[:MAX_PARTITIONS_CHECKED]
    if len(checked) <= 1:
        summaries = [_partition_state_summary(p) for p in checked]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(checked))) as pool:
            summaries = list(pool.map(_partition_state_summary, checked))

    running = [s for s in summaries if s["running"] is True]
    not_running = [s for s in summaries if s["running"] is False]
    unknown = [s for s in summaries if s["running"] is None]
    return {
        "available": True,
        "partitions": matched,
        "checked": len(checked),
        "truncated": len(matched) > MAX_PARTITIONS_CHECKED,
        "running": running,
        "not_running": not_running,
        "unknown": unknown,
        "is_updated_tz": TZ_NOTE,
        "note": note,
    }


@tool
def list_is_servers(partition: str) -> dict:
    """List IS servers (e.g. RunCtrl, RunParams, DF) published in a partition."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    srvs = webis.list_servers(part)
    return {
        "partition": part,
        "available": True,
        "total": len(srvs),
        "servers": [{"name": s.get("name"), "host": s.get("host")} for s in srvs],
    }


@tool
def list_is_objects(partition: str, server: str = "", name_contains: str = "",
                    limit: int = 100) -> dict:
    """List IS objects in ONE specified IS server of a partition.

    Both `partition` and `server` are required and validated case-insensitively against live
    Webis listings. Calling without `server` returns an error with the available servers.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    srv, err = validation.resolve_server(part, server)
    if err is not None:
        return err
    objs = webis.list_objects(part, srv)
    needle = (name_contains or "").strip().lower()
    matched = [o for o in objs if needle in str(o.get("name", "")).lower()]
    cap = max(1, min(int(limit), 200))
    return {
        "partition": part,
        "server": srv,
        "available": True,
        "total": len(matched),
        "truncated": len(matched) > cap,
        "objects": matched[:cap],
        "is_updated_tz": TZ_NOTE,
    }


# Verified live (docs/ASSUMPTIONS_FOR_SUPERVISOR.md): lastCmdFull and lastTransitionFull hold no
# sender field. In the archive, START, STOP etc. change lastTransitionName, not lastCmdName.
SENDER_NOTE = (
    "IS RCStateInfo does not record who sent a command: lastCmdFull and lastTransitionFull hold no "
    "sender field, so an ID inside them is not a sender. Transitions (lastTransitionName, e.g. "
    "START) are commands too, so an empty lastCmdName does not mean no command was sent. Who sent "
    "a command is in the Run Control logs, ERS or the Access Manager."
)


@tool
def read_is_object(partition: str, server: str, object_name: str) -> dict:
    """Read a single IS object: all attributes, IS descriptions, type, and update timestamp."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    srv, err = validation.resolve_server(part, server)
    if err is not None:
        return err
    obj_clean, err = validation.validate_object_name(object_name, srv)
    if err is not None:
        return err
    o = webis.get_object(part, srv, obj_clean)
    return {
        "partition": part,
        "server": srv,
        "available": True,
        "name": o["name"],
        "type": o["type"],
        "attributes": {k: _trim(v) for k, v in o["attributes"].items()},
        "descriptions": {k: _trim(v) for k, v in o["descriptions"].items() if v},
        "is_updated": o["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(o["updated"]),
        **({"command_sender_note": SENDER_NOTE} if o["type"] == "RCStateInfo" else {}),
        "source": o["source"],
    }


# ---------------------------------------------------------------- Run Control & RunParams

def _mode(part: str) -> dict:
    """Physics/StandBy mode of a RUNNING partition, as the Run Status page header shows it
    (`ATLAS.js` printHeader: `RunParams.Ready4Physics.ready4physics` True -> Physics, else StandBy).
    When IS does not publish the object (e.g. a local test partition), the mode is unknown."""
    try:
        o = webis.get_object(part, "RunParams", "Ready4Physics")
    except webis.WebisError as e:
        return {"mode": None, "mode_note": f"Ready4Physics not available ({e.code}): mode unknown"}
    v = o["attributes"].get("ready4physics")
    if isinstance(v, str):
        v = {"true": True, "false": False}.get(v.strip().lower(), v)
    if not isinstance(v, bool):
        return {"mode": None, "ready4physics": v,
                "mode_note": "RunParams.Ready4Physics has no true/false ready4physics: mode unknown"}
    return {"mode": "Physics" if v else "StandBy", "ready4physics": v}


def _header(part: str, state: str | None, mode: str | None = None) -> str:
    """The Run Status page header sentence (`ATLAS.js` printHeader) for this partition."""
    if state == "RUNNING":
        return (f"{part} is running in {mode} mode" if mode
                else f"{part} is running (Physics/StandBy mode unknown)")
    return f"{part} is not running (RC state={state or 'NONE'})"


def _run_state_for(part: str) -> dict:
    ctl = tdaq.root_controller(part)
    obj = webis.get_object(part, "RunCtrl", ctl)
    a = obj["attributes"]
    if not a.get("state"):
        return {**_missing_attribute(part, obj, "state"), "running": None}
    mode = _mode(part) if a["state"] == "RUNNING" else {}
    return {
        "partition": part,
        "available": True,
        "present_in_is": True,
        "header": _header(part, a["state"], mode.get("mode")),
        "controller": ctl,
        "state": a["state"],
        "running": a["state"] == "RUNNING",
        **mode,
        "busy": a.get("busy"),
        "fault": a.get("fault"),
        "transitioning": a.get("transitioning"),
        "current_transition": a.get("currentTransitionName") or None,
        "current_transition_args": a.get("currentTransitionArgs"),
        "last_transition": a.get("lastTransitionName") or None,
        "last_cmd": a.get("lastCmdName") or None,
        "last_cmd_args": a.get("lastCmdArgs"),
        "transition_time": a.get("transitionTime"),
        **_transition_unit(obj, a.get("transitionTime")),
        "error_reasons": a.get("errorReasons"),
        "bad_children": a.get("badChildren"),
        "last_transition_time": None,
        "last_transition_time_note": "not published by IS; is_updated is NOT the transition time",
        "command_sender_note": SENDER_NOTE,
        "is_updated": obj["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(obj["updated"]),
        "source": obj["source"],
    }


def _not_in_is(err: dict) -> dict:
    """Status of a partition that Webis does not list: it has no Run Control state, so it is not
    running. `ATLAS.js` shows an empty state as NONE: "ATLAS is not running (RC state=NONE)"."""
    name = str(err.get("requested") or "")
    return {
        "partition": name,
        "available": True,
        "present_in_is": False,
        "header": _header(name, None),
        "state": None,
        "running": False,
        "detail": (f"Partition {name!r} is not present in IS (Webis) now, so it has no Run Control "
                   "state and is not running. If the name looks misspelled, ask the user which of "
                   "available_partitions they mean."),
        "available_partitions": err.get("available_partitions", []),
        "total_available": err.get("total_available"),
    }


@tool
def get_run_state(partition: str) -> dict:
    """Current Run Control state of a partition, with the Run Status page `header` sentence and,
    when RUNNING, the Physics/StandBy `mode` (`state`, `busy`, `fault`, `current_transition`,
    `last_transition`, `last_cmd`, `transition_time`, `error_reasons`, `bad_children`, `is_updated`).
    `partition` is required and matched case-insensitively. A partition not present in IS is
    reported as not running.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _not_in_is(err) if err["reason"] == validation.NOT_IN_IS else err
    return _run_state_for(part)


MAX_CONTROLLERS = 100


@tool
def get_controllers(partition: str, name_contains: str = "",
                    only_faults: bool = False, only_busy: bool = False) -> dict:
    """Current Run Control state of applications in `partition` (`RunCtrl.*` of type `RCStateInfo`).

    Reports `state`, `busy`, `fault`, `transitioning`, `current_transition`, `last_transition`,
    `last_cmd`, raw `transition_time`, `error_reasons`, and `bad_children` (no PMG). Useful for
    checking which controllers are in error, which are busy, or which had the largest
    `transition_time` on the last transition.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    objs = webis.list_objects(part, "RunCtrl")
    needle = (name_contains or "").strip().lower()
    rc_names = [
        o["name"].split(".", 1)[1]
        for o in objs
        if isinstance(o, dict)
        and o.get("type") == "RCStateInfo"
        and isinstance(o.get("name"), str)
        and "." in o["name"]
        and needle in o["name"].lower()
    ]
    checked = rc_names[:MAX_CONTROLLERS]

    def _read_one(ctl_name: str) -> dict:
        try:
            o = webis.get_object(part, "RunCtrl", ctl_name)
        except webis.WebisError as e:
            return {"controller": ctl_name, "available": False, "reason": e.code, "detail": e.description}
        a = o["attributes"]
        return {
            "controller": ctl_name,
            "available": True,
            "state": a.get("state"),
            "busy": a.get("busy"),
            "fault": a.get("fault"),
            "transitioning": a.get("transitioning"),
            "current_transition": a.get("currentTransitionName") or None,
            "last_transition": a.get("lastTransitionName") or None,
            "last_cmd": a.get("lastCmdName") or None,
            "transition_time": a.get("transitionTime"),
            **_transition_unit(o, a.get("transitionTime")),
            "error_reasons": _trim(a.get("errorReasons")),
            "bad_children": _trim(a.get("badChildren")),
            "is_updated": o["updated"],
            "is_updated_time": is_instant(o["updated"]),
        }

    if len(checked) <= 1:
        rows = [_read_one(n) for n in checked]
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(checked))) as pool:
            rows = list(pool.map(_read_one, checked))

    faulted = [r for r in rows if r.get("fault") is True]
    busy_rows = [r for r in rows if r.get("busy") is True]
    unreadable = [r["controller"] for r in rows if not r.get("available")]
    timed = [
        r for r in rows
        if isinstance(r.get("transition_time"), (int, float))
        and not isinstance(r.get("transition_time"), bool)
    ]
    slowest = max(timed, key=lambda r: r["transition_time"]) if timed else None
    slowest_row = (
        {
            "controller": slowest["controller"],
            "transition_time": slowest["transition_time"],
            "transition_time_unit": slowest.get("transition_time_unit"),
            "transition_time_seconds": slowest.get("transition_time_seconds"),
            "last_transition": slowest.get("last_transition"),
        }
        if slowest is not None else None
    )

    shown = rows
    if only_faults:
        shown = faulted
    elif only_busy:
        shown = busy_rows

    # Counts are totals only when every matching controller was read. Otherwise they are given
    # under *_in_checked names, so "0 faulted" is never said about controllers nobody looked at.
    complete = len(rc_names) <= MAX_CONTROLLERS and not unreadable
    if complete:
        counts = {"faulted_count": len(faulted), "busy_count": len(busy_rows),
                  "slowest_transition": slowest_row}
    else:
        counts = {
            "faulted_count": None, "busy_count": None, "slowest_transition": None,
            "faulted_in_checked": len(faulted), "busy_in_checked": len(busy_rows),
            "slowest_transition_in_checked": slowest_row,
            "note": (f"Only {len(checked) - len(unreadable)} of {len(rc_names)} matching "
                     "controllers were read, so the counts are not totals: say so in the answer. "
                     "name_contains narrows the list."),
        }
    return {
        "partition": part,
        "available": bool(rows),
        "total_controllers": len(rc_names),
        "checked": len(checked),
        "unreadable": unreadable,
        "complete": complete,
        **counts,
        "controllers": shown,
        "is_updated_tz": TZ_NOTE,
    }


def _run_info_for(part: str) -> dict:
    obj = webis.get_object(part, "RunParams", "RunParams")
    a = obj["attributes"]
    sor = is_time(a.get("timeSOR"))
    eor = is_time(a.get("timeEOR"))
    return {
        "partition": part,
        "available": True,
        "run_number": a.get("run_number"),
        "run_type": a.get("run_type"),
        "recording_enabled": a.get("recording_enabled"),
        "start_of_run": sor,
        "start_of_run_time": is_instant(sor),
        "end_of_run": eor,
        "end_of_run_time": is_instant(eor),
        "max_events": a.get("max_events"),
        "project_tag": a.get("T0_project_tag") or None,
        "filename_tag": a.get("filename_tag") or None,
        "trigger_type": a.get("trigger_type"),
        "beam_type": a.get("beam_type"),
        "beam_energy": a.get("beam_energy"),
        "detector_mask": a.get("det_mask"),
        "is_updated": obj["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(obj["updated"]),
        "source": obj["source"],
    }


@tool
def get_run_info(partition: str) -> dict:
    """Current run parameters of a partition from `RunParams.RunParams`."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    return _run_info_for(part)


def _run_timing_for(part: str, run_info: dict | None = None) -> dict:
    try:
        o = webis.get_object(part, "RunParams", "LumiBlock")
        a = o["attributes"]
        t_ns = a.get("Time")
        dt = datetime.fromtimestamp(t_ns / 1e9, tz=timezone.utc) if t_ns else None
        lumi = {
            "available": True,
            "run_number": a.get("RunNumber"),
            "lumiblock": a.get("LumiBlockNumber"),
            "started_utc": dt.isoformat() if dt else None,
            "started": tdaq.describe(dt) if dt else None,
            "is_updated": o["updated"],
            "is_updated_time": is_instant(o["updated"]),
            "source": o["source"],
        }
    except webis.WebisError as e:
        lumi = _error_dict(e)

    act = _read_value(part, "RunParams", "RunInfo", "activeTime")
    if act["available"]:
        sec = act["value"]
        active = {
            "available": True,
            "seconds": sec,
            "hhmmss": hhmmss(sec) if isinstance(sec, (int, float)) else None,
            "is_updated": act["is_updated"],
            "is_updated_time": act.get("is_updated_time"),
            "source": act["source"],
        }
    else:
        active = act

    if run_info is not None and run_info.get("available"):
        sor = {
            "available": True,
            "time": run_info["start_of_run"],
            "instant": run_info.get("start_of_run_time"),
            "is_updated": run_info["is_updated"],
            "is_updated_time": run_info.get("is_updated_time"),
            "source": run_info["source"],
        }
    else:
        raw_sor = _read_value(part, "RunParams", "RunParams", "timeSOR")
        if raw_sor["available"]:
            sor = {
                "available": True,
                "time": is_time(raw_sor["value"]),
                "instant": is_instant(raw_sor["value"]),
                "is_updated": raw_sor["is_updated"],
                "is_updated_time": raw_sor.get("is_updated_time"),
                "source": raw_sor["source"],
            }
        else:
            sor = raw_sor

    items = {"lumiblock": lumi, "active_time": active, "start_of_run": sor}
    return {
        "partition": part,
        "available": any(v.get("available") for v in items.values()),
        **items,
        "is_updated_tz": TZ_NOTE,
    }


@tool
def get_run_timing(partition: str) -> dict:
    """Current luminosity block, active time, and start of run for a partition."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    return _run_timing_for(part)


@tool
def get_event_counters(partition: str) -> dict:
    """Current event counters (L1 triggers, accepted/delivered events, recorded events)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return err
    items = {
        "l1_triggers": _read_value(part, "DF", "HLTSV.Events", "LVL1Events"),
        "accepted_events": _read_value(part, "DF", "TopMIG-IS:HLT.info", "OutputDeliveredEvents"),
        "recorded_events": _read_value(
            part, "DF", "TopMIG-IS:HLT.Counters.Global", "WritingTotalEvents"
        ),
    }
    return {
        "partition": part,
        "available": any(v.get("available") for v in items.values()),
        **items,
        "is_updated_tz": TZ_NOTE,
    }


@tool
def get_partition_overview(partition: str) -> dict:
    """Combined snapshot of a partition: Run Control state, RunParams, and run timing.
    A partition not present in IS is reported as not running."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _not_in_is(err) if err["reason"] == validation.NOT_IN_IS else err
    try:
        state = _run_state_for(part)
    except webis.WebisError as e:
        state = {"partition": part, **_error_dict(e), "running": None}
    try:
        info = _run_info_for(part)
    except webis.WebisError as e:
        info = {"partition": part, **_error_dict(e)}
    timing = _run_timing_for(part, run_info=info)
    return {
        "partition": part,
        "available": any(x.get("available") for x in (state, info, timing)),
        "running": state.get("running"),
        "state": state,
        "run_info": info,
        "timing": timing,
    }


if __name__ == "__main__":
    mcp.run()
