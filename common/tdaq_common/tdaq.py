"""TDAQ facts both assistants need, and the shared time format."""

from datetime import datetime, timezone
import html
import re
from zoneinfo import ZoneInfo

CERN = ZoneInfo("Europe/Zurich")
_BR_TAG = re.compile(r"<br\s*/?>", re.I)
_HTML_TAG = re.compile(r"<[^>]+>")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# The top run controller is not called RootController everywhere: in partition initial it is
# DefaultRootController, the only RCStateInfo object there (P-BEAST, 2026-12-10).
ROOT_CONTROLLER = {"initial": "DefaultRootController"}

# Partitions where RUNNING means "the services run", not "ATLAS takes data".
SERVICE_PARTITIONS = ("initial", "initialL1CT", "OLC")


def root_controller(partition: str) -> str:
    """Name of the top run controller, without the RunCtrl. prefix."""
    return ROOT_CONTROLLER.get(partition, "RootController")


def describe(t: datetime) -> dict:
    """An instant, always labelled with its zone: the same format in DAQ-1 and DAQ-2."""
    if t.tzinfo is None:
        raise ValueError("describe() requires a timezone-aware datetime")
    local, utc = t.astimezone(CERN), t.astimezone(timezone.utc)
    return {"cern_local": local.strftime("%Y-%m-%d %H:%M:%S ") + local.tzname(),
            "utc": utc.strftime("%Y-%m-%d %H:%M:%S UTC")}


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
