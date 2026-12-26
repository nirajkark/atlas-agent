"""Shared TDAQ timestamp formatting, text sanitization, and root-controller helper."""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

CERN = ZoneInfo("Europe/Zurich")
_BR_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG = re.compile(r"<[^>]+>")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# The top run controller is not called RootController everywhere: in partition `initial` it is
# DefaultRootController (P-BEAST, 2026-12-10).
ROOT_CONTROLLER: dict[str, str] = {"initial": "DefaultRootController"}


def root_controller(partition: str, overrides: Mapping[str, str] | None = None) -> str:
    """Name of the top run controller for `partition`, without the `RunCtrl.` prefix."""
    mapping = overrides if overrides is not None else ROOT_CONTROLLER
    return mapping.get(partition, "RootController")


def describe(t: datetime) -> dict[str, str]:
    """Format a timezone-aware instant in both CERN local time and UTC."""
    if t.tzinfo is None:
        raise ValueError("describe() requires a timezone-aware datetime")
    local, utc = t.astimezone(CERN), t.astimezone(UTC)
    return {
        "cern_local": local.strftime("%Y-%m-%d %H:%M:%S ") + (local.tzname() or ""),
        "utc": utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
    }


def sanitize_text(text: str, max_len: int = 400, sep: str = " / ") -> str:
    """Strip HTML tags/entities and control characters from untrusted external telemetry strings."""
    if not isinstance(text, str):
        return text
    cleaned = _BR_TAG.sub("\n", text)
    cleaned = _HTML_TAG.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _CTRL.sub("", cleaned)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    joined = sep.join(line for line in lines if line)
    if len(joined) > max_len:
        return joined[:max_len] + f"... [truncated, {len(joined)} chars]"
    return joined
