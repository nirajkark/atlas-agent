"""Time handling: every input needs a time zone, every output names one."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from errors import PBeastError

CERN = ZoneInfo("Europe/Zurich")
ALIASES = {"cern": "Europe/Zurich", "geneva": "Europe/Zurich", "utc": "UTC", "z": "UTC"}


def zone(name: str) -> ZoneInfo:
    key = ALIASES.get(name.strip().lower(), name.strip())
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise PBeastError("bad_timezone", f"unknown time zone {name!r}; use e.g. 'CERN', "
                          "'UTC' or an IANA name like 'Europe/Zurich'") from None


def parse(text: str, tz: str | None = None) -> datetime:
    """Parse an ISO time to an aware UTC datetime."""
    try:
        t = datetime.fromisoformat(text.strip())
    except ValueError:
        raise PBeastError("bad_time", f"cannot read time {text!r}; use ISO format, "
                          "e.g. '2025-10-20T08:00'") from None
    if t.tzinfo is None:
        if not tz:
            raise PBeastError("timezone_required", f"time {text!r} has no time zone; pass "
                              "timezone='CERN' or 'UTC' (they differ by 1-2 hours)")
        t = t.replace(tzinfo=zone(tz))
    return t.astimezone(timezone.utc)
