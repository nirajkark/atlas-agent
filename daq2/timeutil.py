"""Time handling: every input needs a time zone, every output names one."""

from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tdaq_common import tdaq

from errors import PBeastError

CERN = tdaq.CERN
ALIASES = {"cern": "Europe/Zurich", "geneva": "Europe/Zurich", "utc": "UTC", "z": "UTC"}

FIXED = {"CET": timezone(timedelta(hours=1)), "CEST": timezone(timedelta(hours=2))}


def zone(name: str) -> ZoneInfo:
    key = ALIASES.get(name.strip().lower(), name.strip())
    if key != "UTC" and "/" not in key:      # zoneinfo's 'CET' silently means CEST in summer
        raise PBeastError("bad_timezone", f"time zone {name!r} is not accepted; use 'CERN', "
                          "'UTC', an IANA name like 'Europe/Zurich' or a UTC offset")
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise PBeastError("bad_timezone", f"unknown time zone {name!r}; use e.g. 'CERN', "
                          "'UTC' or an IANA name like 'Europe/Zurich'") from None


def _localise(t: datetime, z: ZoneInfo, text: str) -> datetime:
    """Attach a zone; refuse wall-clock times that do not name exactly one instant."""
    first, second = t.replace(tzinfo=z, fold=0), t.replace(tzinfo=z, fold=1)
    if first.utcoffset() != second.utcoffset():
        # A skipped time does not survive a round trip through UTC; a repeated one does.
        back = first.astimezone(timezone.utc).astimezone(z).replace(tzinfo=None)
        kind = "occurs twice" if back == t else "does not exist"
        raise PBeastError("ambiguous_time", f"{text!r} {kind} in {z.key} (clock change); "
                          "give an explicit UTC offset")
    return first


_ISO_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}(?::\d{2}(?::\d{2}(?:\.\d+)?)?|\d{2}(?:\d{2}(?:\.\d+)?)?)"
    r"(?:[Zz]|[+-]\d{2}:?\d{2})?$"
)


def parse(text: str, tz: str | None = None) -> datetime:
    """Parse an ISO time to an aware UTC datetime."""
    if not isinstance(text, str):
        raise PBeastError("bad_time", f"cannot read time {text!r}; use ISO format, "
                          "e.g. '2025-10-20T08:00'")
    cleaned = text.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[Zz]|[+-]\d{2}:?\d{2})?", cleaned):
        raise PBeastError("bad_time", f"{text!r} has no time of day; give e.g. '2025-10-20T08:00'")
    if not _ISO_DATETIME.fullmatch(cleaned):
        raise PBeastError("bad_time", f"cannot read time {text!r}; use ISO format, "
                          "e.g. '2025-10-20T08:00'")
    try:
        t = datetime.fromisoformat(cleaned)
    except ValueError:
        raise PBeastError("bad_time", f"cannot read time {text!r}; use ISO format, "
                          "e.g. '2025-10-20T08:00'") from None
    if not 2000 <= t.year <= 2100:
        raise PBeastError("bad_time", f"year {t.year} cannot be in the archive")
    if t.tzinfo is None:
        if not tz:
            raise PBeastError("timezone_required", f"time {text!r} has no time zone; pass "
                              "timezone='CERN' or 'UTC' (they differ by 1-2 hours)")
        short = tz.strip().upper()
        if short in FIXED:
            t = t.replace(tzinfo=FIXED[short])
            if t.astimezone(CERN).utcoffset() != t.utcoffset():
                clock = t.astimezone(CERN)
                raise PBeastError("ambiguous_time", f"CERN clocks showed {clock.tzname()} that day. "
                                  f"Taken literally, {t:%H:%M} {short} is {clock:%H:%M} on CERN "
                                  f"clocks; or did you mean {t:%H:%M} CERN local time? Use "
                                  "'CERN' or a UTC offset")
        else:
            t = _localise(t, zone(tz), text)
    elif tz:
        z = FIXED.get(tz.strip().upper()) or zone(tz)
        if t.astimezone(z).utcoffset() != t.utcoffset():
            raise PBeastError("conflicting_timezone", f"{text!r} has an offset that does not "
                              f"match time zone {tz!r}")
    return t.astimezone(timezone.utc)


describe = tdaq.describe      # one format for DAQ-1 and DAQ-2


# P-BEAST units (bin/server_web.cpp, pbeast/series-data.h): request parameters `from`/`to`
# are SECONDS since the epoch; data points in the reply are MILLISECONDS.
def to_seconds(t: datetime) -> int:
    return int(t.timestamp())


def from_millis(ms: int) -> datetime:
    if isinstance(ms, bool) or not isinstance(ms, (int, float)):
        raise TypeError(f"milliseconds must be numeric, got {ms!r}")
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)


MAX_WINDOW = timedelta(hours=2)   # project rule: no massive queries


def now() -> datetime:
    return datetime.now(timezone.utc)


def check_window(start: datetime, end: datetime) -> None:
    if end <= start:
        raise PBeastError("bad_window", "the end of the window must be after its start")
    if start > now():
        raise PBeastError("future_time", "the window starts in the future; the archive only "
                          "holds past data")
    if end - start > MAX_WINDOW:
        raise PBeastError("window_too_large", f"window of {end - start} exceeds the limit of "
                          f"{MAX_WINDOW}; ask for a shorter period")
