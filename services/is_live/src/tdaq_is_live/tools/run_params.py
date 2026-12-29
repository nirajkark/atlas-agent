"""RunParams and run-timing tools for live IS via Webis (`get_run_info`, `get_run_timing`)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from tdaq_contracts import EffectClass, describe

from .. import validation, webis
from ..helpers import (
    TZ_NOTE,
    _error_dict,
    _read_value,
    _with_envelope,
    hhmmss,
    is_instant,
    is_time,
)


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


def register(tool: Callable[..., Any]) -> dict[str, Any]:
    """Register RunParams and timing tools on an MCP server via `read_only_tool`."""
    return {
        "get_run_info": tool(effect=EffectClass.READ)(get_run_info),
        "get_run_timing": tool(effect=EffectClass.READ)(get_run_timing),
    }
