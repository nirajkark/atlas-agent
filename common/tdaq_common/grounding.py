"""Grounding check: every number, date and clock time in an answer must come from a tool result
(or from the question).

This replaces guessing from wording: a value the tools never returned is either invented or
computed by the model. Rounding and unit prefixes are allowed (92345 Hz may be written
"92 kHz", 0.018 may be "1.8 %", 942 s may be "15.7 min"); a time written with a zone must
appear with that zone (catches "23:31:42 CEST" copied from a UTC field).
"""

import json
import re

# Model typography: non-breaking hyphens and spaces, thin spaces.
_DASHES = re.compile("[\u2010-\u2015\u2212]")
_NBSP_BETWEEN_DIGITS = re.compile(r"(?<=\d)[\u00a0\u202f\u2009\u2007](?=\d{3}(?!\d))")
_SPACES = re.compile("[\u00a0\u202f\u2009\u2007]")
_URL = re.compile(r"https?://\S+", re.I)

# Metadata keys in tool JSON that must not pollute telemetry numbers/dates (ISS-009).
_META_KEYS = frozenset({
    "source", "url", "series", "rule", "note", "cause", "is_updated_tz",
    "description", "descriptions", "trigger_tool_url", "warning",
})

# Negative lookbehind excludes ISO-8601 UTC offsets like +01:00 or -02:00.
TIME = re.compile(r"(?<![\d.+-])(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?![\d])"
                  r"(?:\s*\(?\s*(CEST|CET|UTC|GMT|Z)\b)?")
# Markdown-tolerant time matcher for repair_zones() (handles **01:24:05** **CET**).
REPAIR_TIME = re.compile(
    r"(?<![\d.+-])(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?![\d])"
    r"(?:[\s*`]*\(?\s*[\s*`]*(CEST|CET|UTC|GMT|Z)\b)"
)
# A source time: "08:00:00 CEST", "2025-10-20 06:00:00 UTC", "...T06:00:00+00:00".
SOURCE_TIME = re.compile(r"(?<![\d.+-])(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?"
                         r"(?:\s*(CEST|CET|UTC|GMT)\b|([+-]\d{2}:\d{2}|Z)\b)?")
OFFSETS = {"+00:00": "UTC", "Z": "UTC", "+01:00": "CET", "+02:00": "CEST"}

# Numbers: optional leading sign (only when not glued to a preceding digit/word), comma/apostrophe
# thousands (NOT plain ASCII space), optional decimal, optional scientific exponent, allowing
# attached units (99999Hz, 500ms, 1.8%), ranges (100-99999), and ratios (100/99999).
NUMBER = re.compile(
    r"(?:(?<![\w.])(-))?"
    r"(?<![\w.])(\d{1,3}(?:[,']\d{3})+|\d+)(\.\d+)?([eE][+-]?\d+)?"
    r"(?![\d:]|\.\d)"
)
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
    r"\s+(\d{4})\b", re.I
)
DATE_WORDS_MDY = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2}),?\s+(\d{4})\b", re.I
)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b")
# Compound prose durations with >= 2 units: "71 h 40 m 40 s", "15 min 42 sec", "2 hours 5 minutes".
DURATION_PROSE = re.compile(
    r"\b(?:(?P<h>\d+)\s*(?:hours?|hrs?|h)\b(?:\s*,?\s*(?:and\s+)?(?P<m>\d+)\s*(?:minutes?|mins?|m)\b)?"
    r"(?:\s*,?\s*(?:and\s+)?(?P<s>\d+)\s*(?:seconds?|secs?|s)\b)?"
    r"|(?P<m2>\d+)\s*(?:minutes?|mins?|m)\b\s*,?\s*(?:and\s+)?(?P<s2>\d+)\s*(?:seconds?|secs?|s)\b)",
    re.I,
)
LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.M)
# First cell of a markdown table row ("| 3 | ..."); masked only when the column counts 1, 2, 3 ...
TABLE_INDEX = re.compile(r"^\s*\|\s*(\d{1,3})\s*\|", re.M)
# Hyphenated identifiers like "Ready-4-Physics" (distinct from numeric ranges/negatives).
HYPHEN_IDENT = re.compile(r"\b[A-Za-z]+-\d+-[A-Za-z]+\b")
# Unit factors a model may apply to a tool value (k, M, G, %, s -> min/h, h -> min ...).
SCALES = (1, 1e-3, 1e-6, 1e-9, 1e3, 1e6, 100, 0.01, 1 / 60, 1 / 3600, 60, 3600, 1 / 1024,
          1 / 1024 ** 2, 1 / 1024 ** 3)
SMALL = 2           # 0, 1 and 2 are too common ("2 hours", "1 controller") to check


def _plain(text: str) -> str:
    text = _DASHES.sub("-", text)
    text = _NBSP_BETWEEN_DIGITS.sub(",", text)
    text = _SPACES.sub(" ", text)
    return text.replace("*", "").replace("`", "")


def _zone(z: str | None, off: str | None = None) -> str | None:
    if z:
        return "UTC" if z in ("GMT", "Z") else z
    return OFFSETS.get(off or "")


def _strip_meta(obj):
    if isinstance(obj, dict):
        return {k: _strip_meta(v) for k, v in obj.items() if k not in _META_KEYS}
    if isinstance(obj, list):
        return [_strip_meta(x) for x in obj]
    if isinstance(obj, str):
        return _URL.sub(" ", obj)
    return obj


def _parse_dates(text: str) -> set[tuple[int, int, int]]:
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


def _numbers(text: str) -> set[float]:
    """Extract signed numeric telemetry values after stripping URLs, dates, and clock times."""
    cleaned = _URL.sub(" ", text)
    cleaned = DATE_ISO.sub(" ", cleaned)
    cleaned = DATE_SLASH.sub(" ", cleaned)
    cleaned = DATE_WORDS_DMY.sub(" ", cleaned)
    cleaned = DATE_WORDS_MDY.sub(" ", cleaned)
    cleaned = SOURCE_TIME.sub(" ", cleaned)
    cleaned = re.sub(r"[+-]\d{2}:\d{2}\b", " ", cleaned)
    out = set()
    for m in NUMBER.finditer(cleaned):
        raw = (m[1] or "") + re.sub(r"[,']", "", m[2]) + (m[3] or "") + (m[4] or "")
        try:
            out.add(float(raw))
        except ValueError:
            pass
    return out


def sources_of(question: str, results) -> str:
    """One text of everything the answer may rest on (excluding URLs and metadata keys)."""
    parts = [_URL.sub(" ", question)]
    for r in results:
        if isinstance(r, str):
            try:
                parsed = json.loads(r)
            except (ValueError, TypeError):
                parts.append(_URL.sub(" ", r))
            else:
                parts.append(json.dumps(_strip_meta(parsed), ensure_ascii=False, default=str))
        else:
            parts.append(json.dumps(_strip_meta(r), ensure_ascii=False, default=str))
    return _plain("\n".join(parts))


def _close(x: float, written: str, values: set[float]) -> bool:
    unsigned = written.lstrip("-")
    if "e" in unsigned.lower():
        tol = max(abs(x) * 1e-3, 1e-9)
    else:
        whole, _, frac = unsigned.partition(".")
        if frac:
            tol = 0.5 * 10 ** -len(frac)
        else:
            digits = whole.lstrip("0") or "0"
            tol = 0.5 * 10 ** (len(digits) - len(digits.rstrip("0"))) if x else 0.5
        tol += 1e-9
    for v in values:
        if (x < 0) != (v < 0) and x != 0:
            continue
        if abs(x - v) <= tol:
            return True
        # Only scale real telemetry values (not small integers 0/1/2) so 1 cannot scale to 1e6.
        if abs(v) > SMALL or (v != 0 and v != int(v)):
            for s in SCALES:
                if s != 1 and abs(x - v * s) <= tol:
                    return True
    return False


def _source_times(sources: str) -> dict:
    """(hour, minute, second or None) -> zone labels the sources give that clock time."""
    out: dict = {}
    for m in SOURCE_TIME.finditer(sources):
        out.setdefault((int(m[1]), m[2], m[3]), set()).add(_zone(m[4], m[5]))
    return out


def _zones_of(src_times: dict, h: int, mm: str, ss: str | None) -> set:
    return set().union(*[v for (sh, sm, s), v in src_times.items()
                         if sh == h and sm == mm and (ss is None or s == ss)] or [set()])


def repair_zones(answer: str, sources: str) -> tuple[str, list[str]]:
    """Correct a wrong zone label on a time copied from a tool: if the sources give this exact
    clock time with ONE zone only, and the answer labels it with another, use the sources' zone.
    ("09:49:59 CET" -> "09:49:59 CEST" when the tool said 09:49:59 CEST.) Returns the text and
    the corrections. Times the model converted itself are left alone (they fail the check)."""
    src_times = _source_times(sources)
    out, fixed, last = [], [], 0
    for m in REPAIR_TIME.finditer(answer):
        z = _zone(m[4])
        zones = _zones_of(src_times, int(m[1]), m[2], m[3]) - {None}
        if len(zones) == 1 and z not in zones:
            right = zones.pop()
            out += [answer[last:m.start(4)], right]
            last = m.end(4)
            fixed.append(f"{_plain(m[0]).strip()} -> {right}")
    return "".join(out) + answer[last:], fixed


def ungrounded(answer: str, sources: str) -> list[str]:
    """Numbers, dates and times in `answer` that no source supports, in order of appearance."""
    text = _plain(answer)
    src_times = _source_times(sources)
    src_dates = _parse_dates(sources)
    values = _numbers(sources)
    src_secs = {abs(v) for v in values}
    bad, used = [], []

    for m in TIME.finditer(text):
        used.append(m.span())
        h, mm, ss, z = int(m[1]), m[2], m[3], _zone(m[4])
        zones = _zones_of(src_times, h, mm, ss)
        hit = bool(zones) or any(k[0] == h and k[1] == mm for k in src_times) and ss is None
        if hit and z and z not in zones:
            bad.append(m[0].strip())          # right clock time, wrong zone label
        elif not hit and not _duration(h, int(mm), int(ss or 0), ss is not None, src_secs):
            bad.append(m[0].strip())

    # Mask ISO UTC offsets (+01:00 / -02:00) so their digits are not checked as numbers.
    for m in re.finditer(r"(?<=\d)[+-]\d{2}:\d{2}\b", text):
        used.append(m.span())

    for m in DATE.finditer(text):
        used.append(m.span())
        ds = _parse_dates(m[0])
        if ds and not (ds & src_dates):
            bad.append(m[0])

    for rx in (DATE_WORDS_DMY, DATE_WORDS_MDY, DATE_SPACED_DMY):
        for m in rx.finditer(text):
            used.append(m.span())
            ds = _parse_dates(m[0] + " 00:00") if rx is DATE_SPACED_DMY else _parse_dates(m[0])
            if ds and not (ds & src_dates):
                bad.append(m[0])

    for m in LIST_MARK.finditer(text):
        used.append(m.span())

    used.extend(_table_index_spans(text))

    for m in HYPHEN_IDENT.finditer(text):
        used.append(m.span())

    # Compound prose durations ("71 h 40 m 40 s", "15 min 42 sec"): verify total seconds.
    for m in DURATION_PROSE.finditer(text):
        h_raw, m_raw, s_raw = m.group("h"), m.group("m") or m.group("m2"), m.group("s") or m.group("s2")
        parts_present = sum(x is not None for x in (h_raw, m_raw, s_raw))
        if parts_present < 2:
            continue          # single-unit durations ("15.7 min") are checked by NUMBER + SCALES
        used.append(m.span())
        h_v, m_v, s_v = int(h_raw or 0), int(m_raw or 0), int(s_raw or 0)
        total = h_v * 3600 + m_v * 60 + s_v
        tol = 1 if s_raw is not None else 60
        colon_exact = f"{h_v:02d}:{m_v:02d}:{s_v:02d}" in sources or f"{h_v}:{m_v:02d}:{s_v:02d}" in sources
        if not colon_exact and not any(abs(total - v) <= tol for v in src_secs):
            bad.append(m[0].strip())

    for m in NUMBER.finditer(text):
        if any(a <= m.start() < b for a, b in used):
            continue
        written = (m[1] or "") + re.sub(r"[,']", "", m[2]) + (m[3] or "") + (m[4] or "")
        try:
            x = float(written)
        except ValueError:
            continue
        if 0 <= x <= SMALL and not m[3] and not m[4]:
            continue
        if not _close(x, written, values):
            bad.append(m[0])
    return bad


def _table_index_spans(text: str) -> list[tuple[int, int]]:
    """Spans of a table's row-number column: first cells that count 1, 2, 3 ... in order.

    A first column holding real values (run numbers, counts) does not count 1..n and stays checked.
    """
    spans, run = [], []
    last_line = None
    for m in TABLE_INDEX.finditer(text):
        line = text.count("\n", 0, m.start())
        if run and line != last_line + 1:
            spans += _counting(run)
            run = []
        run.append(m)
        last_line = line
    spans += _counting(run)
    return spans


def _counting(rows) -> list[tuple[int, int]]:
    if rows and [int(m[1]) for m in rows] == list(range(1, len(rows) + 1)):
        return [m.span(1) for m in rows]
    return []


def _duration(h: int, m: int, s: int, has_s: bool, secs: set[float]) -> bool:
    """'00:15:42' or '15:42' written for a duration the tools gave in seconds."""
    cands = {h * 3600 + m * 60 + s} if has_s else {h * 3600 + m * 60, h * 60 + m}
    return any(abs(c - v) <= 1 for c in cands for v in secs)
