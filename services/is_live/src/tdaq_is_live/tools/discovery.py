"""IS discovery tools: partitions, IS servers, IS objects, and generic object reads."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tdaq_contracts import EffectClass
from tdaq_runtime.core.tooling import parallel_map

from .. import config, validation, webis
from ._common import TZ_NOTE, _trim, _with_envelope, is_instant

MAX_PARTITIONS_CHECKED = 50


def _partition_state_summary(partition: str) -> dict[str, Any]:
    ctl = config.root_controller(partition)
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


def list_partitions(name_contains: str = "", include_states: bool = False) -> dict[str, Any]:
    """List all TDAQ partitions currently known to IS/IPC (optionally filtered by substring).

    Set `include_states=true` to also fetch each matching partition's Run Control state in
    parallel in one tool call (up to 50 partitions).
    """
    names = webis.list_partitions()
    needle = (name_contains or "").strip().lower()
    matched = [n for n in names if needle in n.lower()]
    note = "A partition absent from this list is not currently present in IS."
    if not include_states:
        return {
            "available": True,
            "tier": 3,
            "vocabulary": "is.generic",
            "partitions": matched,
            "total": len(matched),
            "note": note,
        }

    checked = matched[:MAX_PARTITIONS_CHECKED]
    summaries = list(parallel_map(checked, _partition_state_summary).values())
    truncated = len(matched) > MAX_PARTITIONS_CHECKED
    caveats = (
        [
            {
                "kind": "truncated",
                "why": (
                    f"Checked Run Control state for only the first {len(checked)} of "
                    f"{len(matched)} matching partitions; use name_contains to narrow."
                ),
            }
        ]
        if truncated
        else []
    )

    running = [s for s in summaries if s["running"] is True]
    not_running = [s for s in summaries if s["running"] is False]
    unknown = [s for s in summaries if s["running"] is None]
    return {
        "available": True,
        "tier": 3,
        "vocabulary": "rc.fsm",
        "partitions": matched,
        "checked": len(checked),
        "truncated": truncated,
        "caveats": caveats,
        "running": running,
        "not_running": not_running,
        "unknown": unknown,
        "is_updated_tz": TZ_NOTE,
        "note": note,
    }


def list_is_servers(partition: str) -> dict[str, Any]:
    """List IS servers (e.g. RunCtrl, RunParams, DF) published in a partition."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert part is not None
    srvs = webis.list_servers(part)
    return {
        "partition": part,
        "available": True,
        "tier": 3,
        "vocabulary": "is.generic",
        "total": len(srvs),
        "servers": [{"name": s.get("name"), "host": s.get("host")} for s in srvs],
    }


def list_is_objects(
    partition: str,
    server: str = "",
    name_contains: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    """List IS objects in ONE specified IS server of a partition.

    Both `partition` and `server` are required and validated case-insensitively against live
    Webis listings. Calling without `server` returns an error with the available servers.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert part is not None
    srv, err = validation.resolve_server(part, server)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert srv is not None
    objs = webis.list_objects(part, srv)
    needle = (name_contains or "").strip().lower()
    matched = [o for o in objs if needle in str(o.get("name", "")).lower()]
    cap = max(1, min(int(limit), 200))
    truncated = len(matched) > cap
    caveats = (
        [
            {
                "kind": "truncated",
                "why": (
                    f"Returned the first {cap} of {len(matched)} matching IS objects; "
                    "use name_contains or a higher limit (up to 200) to narrow."
                ),
            }
        ]
        if truncated
        else []
    )
    return {
        "partition": part,
        "server": srv,
        "available": True,
        "tier": 3,
        "vocabulary": "is.generic",
        "total": len(matched),
        "truncated": truncated,
        "caveats": caveats,
        "objects": matched[:cap],
        "is_updated_tz": TZ_NOTE,
    }


def read_is_object(partition: str, server: str, object_name: str) -> dict[str, Any]:
    """Read a single IS object: all attributes, IS descriptions, type, and update timestamp."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert part is not None
    srv, err = validation.resolve_server(part, server)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert srv is not None
    obj_clean, err = validation.validate_object_name(object_name, srv)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert obj_clean is not None
    o = webis.get_object(part, srv, obj_clean)
    return {
        "partition": part,
        "server": srv,
        "available": True,
        "tier": 3,
        "vocabulary": "is.generic",
        "name": o["name"],
        "type": o["type"],
        "attributes": {k: _trim(v) for k, v in o["attributes"].items()},
        "descriptions": {k: _trim(v) for k, v in o["descriptions"].items() if v},
        "is_updated": o["updated"],
        "is_updated_tz": TZ_NOTE,
        "is_updated_time": is_instant(o["updated"]),
        "source": o["source"],
    }


def register(tool: Callable[..., Any]) -> dict[str, Any]:
    """Register all IS discovery tools on an MCP server via `read_only_tool`."""
    return {
        "list_partitions": tool(effect=EffectClass.READ_HEAVY)(list_partitions),
        "list_is_servers": tool(effect=EffectClass.READ)(list_is_servers),
        "list_is_objects": tool(effect=EffectClass.READ)(list_is_objects),
        "read_is_object": tool(effect=EffectClass.READ)(read_is_object),
    }
