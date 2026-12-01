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
