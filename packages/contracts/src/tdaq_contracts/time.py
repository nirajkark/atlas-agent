"""Shared TDAQ timezone and instant formatting helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

CERN = ZoneInfo("Europe/Zurich")


def describe(t: datetime) -> dict[str, str]:
    """Format a timezone-aware instant in both CERN local time and UTC."""
    if t.tzinfo is None:
        raise ValueError("describe() requires a timezone-aware datetime")
    local, utc = t.astimezone(CERN), t.astimezone(UTC)
    return {
        "cern_local": local.strftime("%Y-%m-%d %H:%M:%S ") + (local.tzname() or ""),
        "utc": utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
    }


__all__ = ["CERN", "describe"]
