"""Run Control and RunParams tools for live IS via Webis."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from tdaq_contracts import EffectClass
from tdaq_runtime.core.formatting import describe
from tdaq_runtime.core.tooling import parallel_map

from .. import config, validation, webis
from ._common import (
    TZ_NOTE,
    _error_dict,
    _missing_attribute,
    _read_value,
    _transition_unit,
    _trim,
    _with_envelope,
    hhmmss,
    is_instant,
    is_time,
)

MAX_CONTROLLERS = 100

_COMMAND_SENDER_UNANSWERED = {
    "question": "command_sender",
    "why": (
        "IS RCStateInfo does not record sender identity; "
        "check Run Control logs, ERS, or Access Manager."
    ),
}


def _mode(part: str) -> dict[str, Any]:
    """Physics/StandBy mode of a RUNNING partition, as the Run Status page header shows it
    (`ATLAS.js` printHeader: `RunParams.Ready4Physics.ready4physics` True -> Physics, else StandBy).
    When IS does not publish the object (e.g. a local test partition), the mode is unknown.
    """
    try:
        o = webis.get_object(part, "RunParams", "Ready4Physics")
    except webis.WebisError as e:
        return {"mode": None, "mode_note": f"Ready4Physics not available ({e.code}): mode unknown"}
    v = o["attributes"].get("ready4physics")
    if isinstance(v, str):
        v = {"true": True, "false": False}.get(v.strip().lower(), v)
    if not isinstance(v, bool):
        return {
            "mode": None,
            "ready4physics": v,
            "mode_note": "RunParams.Ready4Physics has no true/false ready4physics: mode unknown",
        }
    return {"mode": "Physics" if v else "StandBy", "ready4physics": v}


def _header(part: str, state: str | None, mode: str | None = None) -> str:
    """The Run Status page header sentence (`ATLAS.js` printHeader) for this partition."""
    if state == "RUNNING":
        return (
            f"{part} is running in {mode} mode"
            if mode
            else f"{part} is running (Physics/StandBy mode unknown)"
        )
    return f"{part} is not running (RC state={state or 'NONE'})"


def _run_state_for(part: str) -> dict[str, Any]:
    ctl = config.root_controller(part)
    obj = webis.get_object(part, "RunCtrl", ctl)
    a = obj["attributes"]
    if not a.get("state"):
        return {
            **_missing_attribute(part, obj, "state"),
            "vocabulary": "rc.fsm",
            "running": None,
        }
    mode = _mode(part) if a["state"] == "RUNNING" else {}
    return {
        "partition": part,
        "available": True,
        "tier": 3,
        "vocabulary": "rc.fsm",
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
        "command_sender_note": (
            "IS RCStateInfo does not record who sent a command; sender identity requires "
            "Run Control logs, ERS, or Access Manager."
        ),
        "not_answered": [_COMMAND_SENDER_UNANSWERED],
        "is_updated": obj["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(obj["updated"]),
        "source": obj["source"],
    }


def get_run_state(partition: str) -> dict[str, Any]:
    """Current Run Control state of a partition, with the Run Status page `header` sentence and,
    when RUNNING, the Physics/StandBy `mode` (`state`, `busy`, `fault`, `current_transition`,
    `last_transition`, `last_cmd`, `transition_time`, `error_reasons`, `bad_children`, `is_updated`).
    `partition` is required and matched case-insensitively. Returns `available=false` when the
    partition is missing, possibly misspelled, or not currently present in IS.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="rc.fsm")
    assert part is not None
    return _run_state_for(part)


def get_controllers(
    partition: str,
    name_contains: str = "",
    only_faults: bool = False,
    only_busy: bool = False,
) -> dict[str, Any]:
    """Current Run Control state of applications in `partition` (`RunCtrl.*` of type `RCStateInfo`).

    Reports `state`, `busy`, `fault`, `transitioning`, `current_transition`, `last_transition`,
    `last_cmd`, raw `transition_time`, `error_reasons`, and `bad_children` (no PMG). Useful for
    checking which controllers are in error, which are busy, or which had the largest
    `transition_time` on the last transition.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="rc.fsm")
    assert part is not None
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

    def _read_one(ctl_name: str) -> dict[str, Any]:
        try:
            o = webis.get_object(part, "RunCtrl", ctl_name)
        except webis.WebisError as e:
            return {
                "controller": ctl_name,
                "available": False,
                "reason": e.code,
                "detail": e.description,
            }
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

    rows = list(parallel_map(checked, _read_one).values())

    faulted = [r for r in rows if r.get("fault") is True]
    busy_rows = [r for r in rows if r.get("busy") is True]
    unreadable = [r["controller"] for r in rows if not r.get("available")]
    timed = [
        r
        for r in rows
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
        if slowest is not None
        else None
    )

    shown = rows
    if only_faults:
        shown = faulted
    elif only_busy:
        shown = busy_rows

    # Counts are totals only when every matching controller was read. Otherwise they are given
    # under *_in_checked names, so "0 faulted" is never said about controllers nobody looked at.
    complete = len(rc_names) <= MAX_CONTROLLERS and not unreadable
    caveats: list[dict[str, str]] = []
    if complete:
        counts: dict[str, Any] = {
            "faulted_count": len(faulted),
            "busy_count": len(busy_rows),
            "slowest_transition": slowest_row,
        }
    else:
        reasons_parts: list[str] = []
        if len(rc_names) > MAX_CONTROLLERS:
            reasons_parts.append(
                f"capped at {MAX_CONTROLLERS} of {len(rc_names)} matching controllers"
            )
        if unreadable:
            reasons_parts.append(
                f"{len(unreadable)} of {len(checked)} checked controllers were unreadable"
            )
        note = (
            f"Only {len(checked) - len(unreadable)} of {len(rc_names)} matching "
            "controllers were read, so the counts are not totals: say so in the answer. "
            "name_contains narrows the list."
        )
        caveats.append(
            {
                "kind": "incomplete_scan",
                "why": f"{note} ({'; '.join(reasons_parts)})",
            }
        )
        counts = {
            "faulted_count": None,
            "busy_count": None,
            "slowest_transition": None,
            "faulted_in_checked": len(faulted),
            "busy_in_checked": len(busy_rows),
            "slowest_transition_in_checked": slowest_row,
            "note": note,
        }

    result: dict[str, Any] = {
        "partition": part,
        "available": bool(rows),
        "tier": 3,
        "vocabulary": "rc.fsm",
        "total_controllers": len(rc_names),
        "checked": len(checked),
        "unreadable": unreadable,
        "complete": complete,
        "caveats": caveats,
        **counts,
        "controllers": shown,
        "is_updated_tz": TZ_NOTE,
    }
    if not rows:
        result["reason"] = "no_matching_controllers" if needle else "no_controllers"
        result["detail"] = (
            f"No RCStateInfo controllers matched {name_contains!r} in partition {part}."
            if needle
            else f"No RCStateInfo controllers found in RunCtrl for partition {part}."
        )
    return result


def _run_info_for(part: str) -> dict[str, Any]:
    obj = webis.get_object(part, "RunParams", "RunParams")
    a = obj["attributes"]
    sor = is_time(a.get("timeSOR"))
    eor = is_time(a.get("timeEOR"))
    return {
        "partition": part,
        "available": True,
        "tier": 3,
        "vocabulary": "is.generic",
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


def get_run_info(partition: str) -> dict[str, Any]:
    """Current run parameters of a partition from `RunParams.RunParams`."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert part is not None
    return _run_info_for(part)


def _run_timing_for(part: str, run_info: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        o = webis.get_object(part, "RunParams", "LumiBlock")
        a = o["attributes"]
        t_ns = a.get("Time")
        dt = datetime.fromtimestamp(t_ns / 1e9, tz=UTC) if t_ns else None
        lumi: dict[str, Any] = {
            "available": True,
            "run_number": a.get("RunNumber"),
            "lumiblock": a.get("LumiBlockNumber"),
            "started_utc": dt.isoformat() if dt else None,
            "started": describe(dt) if dt else None,
            "is_updated": o["updated"],
            "is_updated_time": is_instant(o["updated"]),
            "source": o["source"],
        }
    except webis.WebisError as e:
        lumi = _error_dict(e)

    act = _read_value(part, "RunParams", "RunInfo", "activeTime")
    if act["available"]:
        sec = act["value"]
        active: dict[str, Any] = {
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
        sor: dict[str, Any] = {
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
    avail = any(v.get("available") for v in items.values())
    result: dict[str, Any] = {
        "partition": part,
        "available": avail,
        "tier": 3,
        "vocabulary": "is.generic",
        **items,
        "is_updated_tz": TZ_NOTE,
    }
    if not avail:
        result["reason"] = "timing_unavailable"
        result["detail"] = f"None of LumiBlock, activeTime, or timeSOR were available for {part}."
    return result


def get_run_timing(partition: str) -> dict[str, Any]:
    """Current luminosity block, active time, and start of run for a partition."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert part is not None
    return _run_timing_for(part)


def get_partition_overview(partition: str) -> dict[str, Any]:
    """Combined snapshot of a partition: Run Control state, RunParams, and run timing.
    Returns `available=false` when the partition is missing, possibly misspelled, or not present in IS.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="rc.fsm")
    assert part is not None
    try:
        state = _run_state_for(part)
    except webis.WebisError as e:
        state = {"partition": part, **_error_dict(e), "running": None}
    try:
        info = _run_info_for(part)
    except webis.WebisError as e:
        info = {"partition": part, **_error_dict(e)}
    timing = _run_timing_for(part, run_info=info)
    avail = any(x.get("available") for x in (state, info, timing))
    result: dict[str, Any] = {
        "partition": part,
        "available": avail,
        "tier": 3,
        "vocabulary": "rc.fsm",
        "running": state.get("running"),
        "state": state,
        "run_info": info,
        "timing": timing,
    }
    if not avail:
        result["reason"] = "overview_unavailable"
        result["detail"] = f"Could not read Run Control state, RunParams, or timing for {part}."
    return result


def register(tool: Callable[..., Any]) -> dict[str, Any]:
    """Register all Run Control and RunParams tools on an MCP server via `read_only_tool`."""
    return {
        "get_run_state": tool(effect=EffectClass.READ)(get_run_state),
        "get_controllers": tool(effect=EffectClass.READ_HEAVY)(get_controllers),
        "get_run_info": tool(effect=EffectClass.READ)(get_run_info),
        "get_run_timing": tool(effect=EffectClass.READ)(get_run_timing),
        "get_partition_overview": tool(effect=EffectClass.READ)(get_partition_overview),
    }
