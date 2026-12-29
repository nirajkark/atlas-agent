"""Dataflow (DF) event counter tools for live IS via Webis."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tdaq_contracts import EffectClass

from .. import validation
from ..helpers import TZ_NOTE, _read_value, _with_envelope


def get_event_counters(partition: str) -> dict[str, Any]:
    """Current event counters (L1 triggers, accepted/delivered events, recorded events)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return _with_envelope(err, vocabulary="is.generic")
    assert part is not None
    items = {
        "l1_triggers": _read_value(part, "DF", "HLTSV.Events", "LVL1Events"),
        "accepted_events": _read_value(part, "DF", "TopMIG-IS:HLT.info", "OutputDeliveredEvents"),
        "recorded_events": _read_value(
            part, "DF", "TopMIG-IS:HLT.Counters.Global", "WritingTotalEvents"
        ),
    }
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
        result["reason"] = "counters_unavailable"
        result["detail"] = f"No DF event counters were available for partition {part}."
    return result


def register(tool: Callable[..., Any]) -> dict[str, Any]:
    """Register DF event counter tools on an MCP server via `read_only_tool`."""
    return {
        "get_event_counters": tool(effect=EffectClass.READ)(get_event_counters),
    }
