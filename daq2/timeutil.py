"""Time handling: every input needs a time zone, every output names one."""

from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tdaq_common import tdaq

from errors import PBeastError

CERN = tdaq.CERN
ALIASES = {
    "cern": "Europe/Zurich",
    "cern_local": "Europe/Zurich",
    "cern local": "Europe/Zurich",
    "cern time": "Europe/Zurich",
    "cern local time": "Europe/Zurich",
    "geneva": "Europe/Zurich",
    "utc": "UTC",
    "z": "UTC",
}

FIXED = {"CET": timezone(timedelta(hours=1)), "CEST": timezone(timedelta(hours=2))}


_OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


def _parse_offset(name: str) -> timezone | None:
    m = _OFFSET_RE.fullmatch(name)
    if not m:
        return None
    sign = 1 if m[1] == "+" else -1
    hh, mm = int(m[2]), int(m[3])
    if hh > 23 or mm > 59:
        raise PBeastError("bad_timezone", f"invalid UTC offset {name!r}")
    return timezone(sign * timedelta(hours=hh, minutes=mm))


def zone(name: str) -> ZoneInfo | timezone:
    cleaned = name.strip()
    off = _parse_offset(cleaned)
    if off is not None:
        return off
    key = ALIASES.get(cleaned.lower(), cleaned)
    if key != "UTC" and "/" not in key:      # zoneinfo's 'CET' silently means CEST in summer
        raise PBeastError("bad_timezone", f"time zone {name!r} is not accepted; use 'CERN', "
                          "'UTC', an IANA name like 'Europe/Zurich' or a UTC offset")
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise PBeastError("bad_timezone", f"unknown time zone {name!r}; use e.g. 'CERN', "
                          "'UTC' or an IANA name like 'Europe/Zurich'") from None


def _localise(t: datetime, z: ZoneInfo | timezone, text: str) -> datetime:
    """Attach a zone; refuse wall-clock times that do not name exactly one instant."""
    if not isinstance(z, ZoneInfo):
        return t.replace(tzinfo=z)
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
    tz_clean = (tz or "").strip()
    if t.tzinfo is None:
        if not tz_clean:
            raise PBeastError("timezone_required", f"time {text!r} has no time zone; ask the user "
                              "whether it is CERN local time or UTC (they differ by 1-2 hours)")
        short = tz_clean.upper()
        if short in FIXED:
            t = t.replace(tzinfo=FIXED[short])
            if t.astimezone(CERN).utcoffset() != t.utcoffset():
                clock = t.astimezone(CERN)
                raise PBeastError("ambiguous_time", f"CERN clocks showed {clock.tzname()} that day. "
                                  f"Taken literally, {t:%H:%M} {short} is {clock:%H:%M} on CERN "
                                  f"clocks; or did you mean {t:%H:%M} CERN local time? Use "
                                  "'CERN' or a UTC offset")
        else:
            t = _localise(t, zone(tz_clean), text)
    elif tz_clean:
        short = tz_clean.upper()
        z = FIXED.get(short) or zone(tz_clean)
        if t.astimezone(z).utcoffset() != t.utcoffset():
            raise PBeastError("conflicting_timezone", f"{text!r} has an offset that does not "
                              f"match time zone {tz!r}")
        if short in FIXED and t.astimezone(CERN).utcoffset() != t.utcoffset():
            clock = t.astimezone(CERN)
            raise PBeastError("ambiguous_time", f"CERN clocks showed {clock.tzname()} that day; "
                              f"use 'CERN' or a matching offset")
    utc = t.astimezone(timezone.utc)
    if not 2000 <= utc.year <= 2100:
        raise PBeastError("bad_time", f"year {utc.year} cannot be in the archive")
    return utc


describe = tdaq.describe      # one format for DAQ-1 and DAQ-2


# P-BEAST units (bin/server_web.cpp, pbeast/series-data.h): request parameters `from`/`to`
# are SECONDS since the epoch; data points in the reply are MILLISECONDS.
def to_seconds(t: datetime) -> int:
    if t.tzinfo is None:
        raise PBeastError("timezone_required", "to_seconds() requires a timezone-aware datetime")
    return int(t.timestamp())


def to_seconds_ceil(t: datetime) -> int:
    """Inclusive ceiling seconds for window ends with sub-second timestamps."""
    import math
    if t.tzinfo is None:
        raise PBeastError("timezone_required", "to_seconds_ceil() requires a timezone-aware datetime")
    return math.ceil(t.timestamp())


def from_millis(ms: int) -> datetime:
    if isinstance(ms, bool) or not isinstance(ms, (int, float)):
        raise TypeError(f"milliseconds must be numeric, got {ms!r}")
    return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)


MAX_WINDOW = timedelta(hours=2)   # project rule: no massive queries


def now() -> datetime:
    return datetime.now(timezone.utc)


def check_window(start: datetime, end: datetime) -> None:
    if start.tzinfo is None or end.tzinfo is None:
        raise PBeastError("timezone_required", "window bounds must be timezone-aware datetimes")
    if end <= start:
        raise PBeastError("bad_window", "the end of the window must be after its start")
    if start > now():
        raise PBeastError("future_time", "the window starts in the future; the archive only "
                          "holds past data")
    if end - start > MAX_WINDOW:
        raise PBeastError("window_too_large", f"window of {end - start} exceeds the limit of "
                          f"{MAX_WINDOW}; ask for a shorter period")
