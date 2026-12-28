"""Dates, clock times, timezone labels, and compound durations for Typed Grounding v2."""

from __future__ import annotations

import re

# The lookbehinds exclude ISO-8601 UTC offsets like +01:00 or -02:00. After a dash, a time with
# seconds is still read: it ends a range such as "10:15:54-10:15:58" (an offset has no seconds).
TIME = re.compile(
    r"(?<![\d.+])(?:(?<!-)|(?=\d{1,2}:\d{2}:\d{2}))"
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?![\d])"
    r"(?:\s*\(?\s*(CEST|CET|UTC|GMT|Z)\b)?"
)
# A source time: "08:00:00 CEST", "2025-10-20 06:00:00 UTC", "...T06:00:00+00:00".
SOURCE_TIME = re.compile(
    r"(?<![\d.+-])(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?"
    r"(?:\s*(CEST|CET|UTC|GMT)\b|([+-]\d{2}:\d{2}|Z)\b)?"
)
OFFSETS = {"+00:00": "UTC", "Z": "UTC", "+01:00": "CET", "+02:00": "CEST"}

DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DATE_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
DATE_SPACED_DMY = re.compile(r"\b(\d{1,2})\s+(\d{1,2})\s+(\d{2,4})(?=\s+\d{1,2}:\d{2})")
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
DATE_WORDS_DMY = re.compile(
    r"\b(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{4})\b",
    re.IGNORECASE,
)
DATE_WORDS_MDY = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2}),?\s+(\d{4})\b",
    re.IGNORECASE,
)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
# Compound prose durations with >= 2 units: "71 h 40 m 40 s", "15 min 42 sec", "2 hours 5 minutes".
DURATION_PROSE = re.compile(
    r"\b(?:(?P<h>\d+)\s*(?:hours?|hrs?|h)\b"
    r"(?:\s*,?\s*(?:and\s+)?(?P<m>\d+)\s*(?:minutes?|mins?|m)\b)?"
    r"(?:\s*,?\s*(?:and\s+)?(?P<s>\d+)\s*(?:seconds?|secs?|s)\b)?"
    r"|(?P<m2>\d+)\s*(?:minutes?|mins?|m)\b\s*,?\s*(?:and\s+)?(?P<s2>\d+)\s*(?:seconds?|secs?|s)\b)",
    re.IGNORECASE,
)
ISO_OFFSET = re.compile(r"(?<=\d)[+-]\d{2}:\d{2}\b")


def zone(z: str | None, off: str | None = None) -> str | None:
    if z:
        return "UTC" if z in ("GMT", "Z") else z
    return OFFSETS.get(off or "")


def merge_times(
    target: dict[tuple[int, str, str | None], set[str | None]],
    incoming: dict[tuple[int, str, str | None], set[str | None]],
) -> None:
    for key, zones in incoming.items():
        target.setdefault(key, set()).update(zones)


def parse_dates(text: str) -> set[tuple[int, int, int]]:
    out: set[tuple[int, int, int]] = set()
    for m in DATE_ISO.finditer(text):
        out.add((int(m[1]), int(m[2]), int(m[3])))
    for m in DATE_SLASH.finditer(text):
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
        if y < 100:
            y += 2000
        out.add((y, mo, d))
    for m in DATE_SPACED_DMY.finditer(text):
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
        if 1 <= d <= 31 and 1 <= mo <= 12:
            if y < 100:
                y += 2000
            out.add((y, mo, d))
    for m in DATE_WORDS_DMY.finditer(text):
        out.add((int(m[3]), _MONTHS[m[2].lower()], int(m[1])))
    for m in DATE_WORDS_MDY.finditer(text):
        out.add((int(m[3]), _MONTHS[m[1].lower()], int(m[2])))
    return out


def source_times(sources: str) -> dict[tuple[int, str, str | None], set[str | None]]:
    """(hour, minute, second or None) -> zone labels the sources give that clock time."""
    out: dict[tuple[int, str, str | None], set[str | None]] = {}
    for m in SOURCE_TIME.finditer(sources):
        out.setdefault((int(m[1]), m[2], m[3]), set()).add(zone(m[4], m[5]))
    return out


def zones_of(
    src_times: dict[tuple[int, str, str | None], set[str | None]],
    h: int,
    mm: str,
    ss: str | None,
) -> set[str | None]:
    return set().union(*[
        v
        for (sh, sm, s), v in src_times.items()
        if sh == h and sm == mm and (ss is None or s == ss)
    ] or [set()])


def is_duration(h: int, m: int, s: int, has_s: bool, secs: set[float]) -> bool:
    """'00:15:42' or '15:42' written for a duration the tools gave in seconds."""
    cands = {h * 3600 + m * 60 + s} if has_s else {h * 3600 + m * 60, h * 60 + m}
    return any(abs(c - v) <= 1 for c in cands for v in secs)
