"""Shared internal helpers for live IS (Webis) MCP tools."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from tdaq_contracts import describe
from tdaq_server_core.formatting import sanitize_text

from . import config, webis

TZ_NOTE = "local time of the Webis server (not converted)"
MAX_STR = 300
MAX_LIST = 20


def _error_dict(err: webis.WebisError) -> dict[str, Any]:
    return {
        "available": False,
        "tier": 3,
        "reason": err.code,
        "detail": err.description,
        "source": err.url,
    }


def _with_envelope(err: dict[str, Any], *, vocabulary: str) -> dict[str, Any]:
    return {**err, "tier": 3, "vocabulary": vocabulary}


def _parse_is_time(value: Any) -> datetime | None:
    """Naive datetime of an IS timestamp (`D/M/YY HH:MM:SS[.us]`), or None if unreadable."""
    for fmt in ("%d/%m/%y %H:%M:%S.%f", "%d/%m/%y %H:%M:%S"):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except ValueError:
            continue
    return None


def is_time(value: Any):
    """Return the IS timestamp string, or None when IS holds its unset epoch-0 value.

    IS writes an unset time as epoch 0 in the Webis host's local time, e.g. `1/1/70 01:00:00`
    (no leading zeros), so the date is checked after parsing rather than by string prefix.
    """
    if not value:
        return None
    dt = _parse_is_time(value)
    if dt is not None and (dt.year, dt.month, dt.day) == (1970, 1, 1):
        return None
    return value


def is_instant(value: Any) -> dict[str, str] | None:
    """Format an IS timestamp (`DD/MM/YY HH:MM:SS[.us]`) in both CERN local time and UTC."""
    value = is_time(value)
    if not value:
        return None
    dt = _parse_is_time(value)
    if dt is None:
        return None
    return describe(dt.replace(tzinfo=ZoneInfo(config.webis_tz())))


def _transition_unit(obj: dict[str, Any], value: Any) -> dict[str, Any]:
    """Unit of `RCStateInfo.transitionTime`, read from the attribute's own IS description.

    IS describes it as "Time taken by the last transition in milliseconds"; the raw number alone
    led models to write "2177 s" for 2.177 s. If the description names no unit, say so.
    """
    descr = ((obj.get("descriptions") or {}).get("transitionTime") or "").lower()
    unit = "ms" if "millisecond" in descr else "s" if re.search(r"\bseconds?\b", descr) else None
    if unit is None:
        return {"transition_time_unit": "not stated by IS: give the raw number without a unit"}
    out: dict[str, Any] = {"transition_time_unit": unit}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        out["transition_time_seconds"] = round(value / 1000, 3) if unit == "ms" else value
    return out


def hhmmss(seconds: int | float) -> str:
    sign = "-" if seconds < 0 else ""
    s = abs(int(seconds))
    return f"{sign}{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _missing_attribute(partition: str, obj: dict[str, Any], attr: str) -> dict[str, Any]:
    return {
        "partition": partition,
        "available": False,
        "tier": 3,
        "reason": "missing_attribute",
        "detail": f"{obj['name']} has no '{attr}'",
        "source": obj["source"],
    }


def _read_value(partition: str, server: str, obj: str, attr: str) -> dict[str, Any]:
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


def _trim(v: Any) -> Any:
    if isinstance(v, str):
        return sanitize_text(v, max_len=MAX_STR, sep=" ")
    if isinstance(v, list):
        items = [_trim(x) for x in v[:MAX_LIST]]
        return items + [f"... [truncated, {len(v)} items]"] if len(v) > MAX_LIST else items
    return v


__all__ = [
    "MAX_LIST",
    "MAX_STR",
    "TZ_NOTE",
    "_error_dict",
    "_missing_attribute",
    "_read_value",
    "_transition_unit",
    "_trim",
    "_with_envelope",
    "hhmmss",
    "is_instant",
    "is_time",
]
