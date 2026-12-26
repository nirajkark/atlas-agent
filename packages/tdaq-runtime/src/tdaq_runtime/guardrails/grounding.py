"""Typed Grounding v2: every number, exact ID, date, clock time, state, and boolean
claim in an answer must be supported by structured facts extracted from tool results
(or from the user's question for numbers/dates/times).

Replaces flat regex scraping of dumped JSON with structured JSON traversal:
- Strips non-telemetry prose/meta keys (`detail`, `header`, `summary`, `*_note`, etc.)
  so error/explanatory text cannot validate fabricated values.
- Protects exact identifiers (`run_number`, `lumiblock`, `pid`, etc.) in `exact_ids`
  so unit scaling (`SCALES`) and rounding tolerances never apply to them.
- Bounds integer rounding tolerance to at most 1% relative error (fixes "1000 Hz"
  slipping past 1400 via trailing-zero explosion).
- Verifies explicit RC FSM state assertions and boolean flags (`fault`, `busy`,
  `recording_enabled`, `running`, `ready4physics`) without false-positiving on negations.
- Supports optional `prior_tool_results` for immutable archive follow-up turns.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

# Model typography: non-breaking hyphens and spaces, thin spaces.
_DASHES = re.compile("[\u2010-\u2015\u2212]")
_NBSP_BETWEEN_DIGITS = re.compile(r"(?<=\d)[\u00a0\u202f\u2009\u2007](?=\d{3}(?!\d))")
_SPACES = re.compile("[\u00a0\u202f\u2009\u2007]")
_URL = re.compile(r"https?://\S+", re.IGNORECASE)

# Non-telemetry prose/metadata keys stripped completely before fact extraction.
_IGNORED_KEYS = frozenset({
    "detail",
    "header",
    "summary",
    "note",
    "source",
    "series",
    "descriptions",
    "warning",
    "cause",
    "is_updated_tz",
    "command_sender_note",
})

# Exact identifier keys (case-insensitive): never scaled by SCALES or rounded.
_EXACT_ID_KEYS = frozenset({
    "run_number",
    "runnumber",
    "run",
    "lumiblock",
    "lumiblocknumber",
    "lumi_block",
    "pid",
    "http_status",
})

# Keys that carry RC/TDAQ state strings.
_STATE_KEYS = frozenset({
    "state",
    "from_state",
    "to_state",
    "rc_state",
    "fsm_state",
    "previous_state",
    "next_state",
    "current_state",
    "before_state",
    "after_state",
})

# Generic value keys that may hold an uppercase canonical RC state string (e.g. get_series).
_VALUE_STATE_KEYS = frozenset({"value", "values", "from", "to", "before", "after"})

# Canonical RC FSM / operational state tokens tracked by state verification.
KNOWN_STATES = frozenset({
    "ABSENT",
    "NONE",
    "INITIAL",
    "CONFIGURED",
    "CONNECTED",
    "RUNNING",
    "ROIBSTOPPED",
    "DCSTOPPED",
    "HLTSTOPPED",
    "SFOSTOPPED",
    "GTHSTOPPED",
    "STOPPED",
})

# Boolean telemetry flags tracked for consistency checks.
_BOOL_KEYS = frozenset({
    "fault",
    "busy",
    "recording_enabled",
    "running",
    "ready4physics",
})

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
LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
# First cell of a markdown table row ("| 3 | ..."); masked only when the column counts 1, 2, 3 ...
TABLE_INDEX = re.compile(r"^\s*\|\s*(\d{1,3})\s*\|", re.MULTILINE)
# Hyphenated identifiers like "Ready-4-Physics" (distinct from numeric ranges/negatives).
HYPHEN_IDENT = re.compile(r"\b[A-Za-z]+-\d+-[A-Za-z]+\b")
# Unit factors a model may apply to telemetry values (never to exact_ids).
SCALES = (
    1, 1e-3, 1e-6, 1e-9, 1e3, 1e6, 100, 0.01,
    1 / 60, 1 / 3600, 60, 3600,
    1 / 1024, 1 / 1024 ** 2, 1 / 1024 ** 3,
)
SMALL = 2  # 0, 1 and 2 are too common ("2 hours", "1 controller") to check

# --- State & boolean assertion patterns ---

_STATE_ALT = "|".join(sorted(KNOWN_STATES, key=len, reverse=True))
# 1) Explicit "state: X" / "state=X" / "state is X" (case-insensitive)
_STATE_KV = re.compile(
    rf"\b(?:(?:rc|fsm)\s+)?(?:state|status)\s*(?:is|was|:|=)\s*(?P<state>{_STATE_ALT})\b",
    re.IGNORECASE,
)
# 2) Copula + UPPERCASE canonical RC state token ("ATLAS is RUNNING", "is in CONFIGURED")
_STATE_COPULA_UPPER = re.compile(
    rf"\b(?:is|are|was|were)\s+(?:(?:currently|now|still)\s+)?(?:in\s+(?:the\s+)?)?"
    rf"(?P<state>{_STATE_ALT})\b"
)
# 3) Explicit "in [the] X state" (case-insensitive)
_STATE_IN_PHRASE = re.compile(
    rf"\bin\s+(?:the\s+)?(?P<state>{_STATE_ALT})\s+state\b",
    re.IGNORECASE,
)
# 4) Positive lowercase/mixed running assertion ("ATLAS is running", "was currently running")
_RUNNING_COPULA = re.compile(
    r"\b(?:is|are|was|were)\s+(?:(?:currently|now|still)\s+)?running\b",
    re.IGNORECASE,
)

# Clause-level guards: negation or hypothetical framing immediately preceding an assertion.
_CLAUSE_SPLIT = re.compile(r"[.;,\n()]")
_PRECEDING_NEGATION = re.compile(
    r"\b(?:not|never|no\s+longer|neither|nor|without|instead\s+of|rather\s+than|"
    r"unlike|except|isn't|aren't|wasn't|weren't|left|exited|from)\b(?:\s+\w+){0,4}\s*$",
    re.IGNORECASE,
)
_PRECEDING_CONDITIONAL = re.compile(
    r"\b(?:if|whether)\b[^.;,\n()]{0,40}$",
    re.IGNORECASE,
)

# Boolean claim patterns: (claimed_value, regex, requires_negation_guard)
_BOOL_PATTERNS: dict[str, list[tuple[bool, re.Pattern[str], bool]]] = {
    "fault": [
        (False, re.compile(r"\bfault\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (False, re.compile(r"\bno\s+(?:(?:active|reported|current)\s+)?faults?\b", re.IGNORECASE), False),
        (
            False,
            re.compile(r"\b(?:not|no\s+longer|never)\s+(?:in\s+(?:a\s+)?)?fault(?:ed)?\b", re.IGNORECASE),
            False,
        ),
        (False, re.compile(r"\bfault[-\s]?free\b|\bwithout\s+(?:any\s+)?faults?\b", re.IGNORECASE), False),
        (True, re.compile(r"\bfault\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
        (
            True,
            re.compile(
                r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:in\s+(?:a\s+)?)?fault(?:ed)?"
                r"(?:\s+state)?\b",
                re.IGNORECASE,
            ),
            True,
        ),
        (True, re.compile(r"\b(?:has|have|had)\s+(?:a\s+|an\s+active\s+)?fault\b", re.IGNORECASE), True),
        (True, re.compile(r"\bin\s+(?:a\s+)?fault\s+state\b", re.IGNORECASE), True),
    ],
    "busy": [
        (False, re.compile(r"\bbusy\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (False, re.compile(r"\b(?:not|no\s+longer|never)\s+(?:currently\s+)?busy\b", re.IGNORECASE), False),
        (False, re.compile(r"\b(?:isn't|aren't|wasn't|weren't)\s+busy\b", re.IGNORECASE), False),
        (True, re.compile(r"\bbusy\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
        (
            True,
            re.compile(r"\b(?:is|are|was|were)\s+(?:(?:currently|still)\s+)?busy\b", re.IGNORECASE),
            True,
        ),
    ],
    "recording_enabled": [
        (
            False,
            re.compile(
                r"\brecording(?:_enabled)?\s*(?:=|:|\bis\b|\bwas\b)\s*(?:false|disabled|off)\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (
            False,
            re.compile(
                r"\brecording\s+(?:is|was)\s+(?:currently\s+)?(?:not\s+enabled|disabled|off)\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (False, re.compile(r"\bnot\s+recording\b", re.IGNORECASE), False),
        (
            True,
            re.compile(
                r"\brecording(?:_enabled)?\s*(?:=|:|\bis\b|\bwas\b)\s*(?:true|enabled|on)\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (
            True,
            re.compile(r"\brecording\s+(?:is|was)\s+(?:currently\s+)?enabled\b", re.IGNORECASE),
            True,
        ),
    ],
    "running": [
        (False, re.compile(r"\brunning\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (
            False,
            re.compile(
                r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:not|no\s+longer)\s+running\b"
                r"|\b(?:isn't|aren't|wasn't|weren't)\s+running\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (True, re.compile(r"\brunning\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
    ],
    "ready4physics": [
        (False, re.compile(r"\bready4physics\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (True, re.compile(r"\bready4physics\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
    ],
}


@dataclass
class GroundingSources:
    """Typed grounding facts extracted from the question and tool results."""

    raw_text: str = ""
    exact_ids: set[int] = field(default_factory=set)
    numbers: set[float] = field(default_factory=set)
    times: dict[tuple[int, str, str | None], set[str | None]] = field(default_factory=dict)
    dates: set[tuple[int, int, int]] = field(default_factory=set)
    states: set[str] = field(default_factory=set)
    booleans: dict[str, set[bool]] = field(default_factory=dict)
    has_tool_data: bool = False


def _plain(text: str) -> str:
    text = _DASHES.sub("-", text)
    text = _NBSP_BETWEEN_DIGITS.sub(",", text)
    text = _SPACES.sub(" ", text)
    return text.replace("*", "").replace("`", "")


def _zone(z: str | None, off: str | None = None) -> str | None:
    if z:
        return "UTC" if z in ("GMT", "Z") else z
    return OFFSETS.get(off or "")


def _merge_times(
    target: dict[tuple[int, str, str | None], set[str | None]],
    incoming: dict[tuple[int, str, str | None], set[str | None]],
) -> None:
    for key, zones in incoming.items():
        target.setdefault(key, set()).update(zones)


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
    out: set[float] = set()
    for m in NUMBER.finditer(cleaned):
        raw = (m[1] or "") + re.sub(r"[,']", "", m[2]) + (m[3] or "") + (m[4] or "")
        try:
            out.add(float(raw))
        except ValueError:
            pass
    return out


def _source_times(sources: str) -> dict[tuple[int, str, str | None], set[str | None]]:
    """(hour, minute, second or None) -> zone labels the sources give that clock time."""
    out: dict[tuple[int, str, str | None], set[str | None]] = {}
    for m in SOURCE_TIME.finditer(sources):
        out.setdefault((int(m[1]), m[2], m[3]), set()).add(_zone(m[4], m[5]))
    return out


def _is_ignored_key(key: str) -> bool:
    kl = key.lower()
    return kl in _IGNORED_KEYS or kl.endswith("_note")


def _extract_obj(
    obj: object,
    src: GroundingSources,
    raw_parts: list[str],
    *,
    in_exact_id: bool = False,
    in_state_field: bool = False,
    bool_key: str | None = None,
) -> None:
    if obj is None:
        return
    if isinstance(obj, bool):
        if bool_key is not None:
            src.booleans.setdefault(bool_key, set()).add(obj)
        return
    if isinstance(obj, int):
        if in_exact_id:
            src.exact_ids.add(obj)
        else:
            src.numbers.add(float(obj))
        return
    if isinstance(obj, float):
        if in_exact_id and obj.is_integer():
            src.exact_ids.add(int(obj))
        else:
            src.numbers.add(obj)
        return
    if isinstance(obj, str):
        plain = _plain(_URL.sub(" ", obj))
        stripped = plain.strip()
        if in_exact_id:
            if re.fullmatch(r"-?\d+", stripped):
                src.exact_ids.add(int(stripped))
                return
            # Non-numeric string under an exact-ID key: collect dates/times, skip scalable numbers.
            _merge_times(src.times, _source_times(plain))
            src.dates.update(_parse_dates(plain))
            return
        if in_state_field and stripped:
            upper = stripped.upper()
            if upper in KNOWN_STATES or re.fullmatch(r"[A-Z][A-Z0-9_]*", upper):
                src.states.add(upper)
        _merge_times(src.times, _source_times(plain))
        src.dates.update(_parse_dates(plain))
        src.numbers.update(_numbers(plain))
        if stripped:
            raw_parts.append(plain)
        return
    if isinstance(obj, list):
        for item in obj:
            _extract_obj(
                item,
                src,
                raw_parts,
                in_exact_id=in_exact_id,
                in_state_field=in_state_field,
                bool_key=None,
            )
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = str(k)
            if _is_ignored_key(key):
                continue
            kl = key.lower()
            child_exact = (kl in _EXACT_ID_KEYS) or (in_exact_id and kl in ("value", "values"))
            child_state = (kl in _STATE_KEYS) or (in_state_field and kl in ("value", "values"))
            child_bool = kl if kl in _BOOL_KEYS else (bool_key if kl == "value" else None)
            if kl in _VALUE_STATE_KEYS and isinstance(v, str) and v.strip() in KNOWN_STATES:
                src.states.add(v.strip())
            _extract_obj(
                v,
                src,
                raw_parts,
                in_exact_id=child_exact,
                in_state_field=child_state,
                bool_key=child_bool,
            )
        return
    # Fallback for any non-JSON Python object (e.g. datetime/Decimal): inspect its string form.
    plain = _plain(_URL.sub(" ", str(obj)))
    _merge_times(src.times, _source_times(plain))
    src.dates.update(_parse_dates(plain))
    src.numbers.update(_numbers(plain))
    if plain.strip():
        raw_parts.append(plain)


def _ingest_result(item: object, src: GroundingSources, raw_parts: list[str]) -> None:
    if isinstance(item, str):
        try:
            parsed = json.loads(item)
        except (ValueError, TypeError):
            plain = _plain(_URL.sub(" ", item))
            if plain.strip():
                src.has_tool_data = True
                _merge_times(src.times, _source_times(plain))
                src.dates.update(_parse_dates(plain))
                src.numbers.update(_numbers(plain))
                raw_parts.append(plain)
            return
        if parsed not in (None, "", {}, []):
            src.has_tool_data = True
        _extract_obj(parsed, src, raw_parts)
    else:
        if item not in (None, "", {}, []):
            src.has_tool_data = True
        _extract_obj(item, src, raw_parts)


def sources_of(
    question: str,
    tool_results: Sequence[object],
    *,
    prior_tool_results: Sequence[object] | None = None,
) -> GroundingSources:
    """Extract typed grounding facts from `question`, `tool_results`, and `prior_tool_results`."""
    src = GroundingSources()
    raw_parts: list[str] = []

    q_plain = _plain(_URL.sub(" ", question or ""))
    q_numbers: set[float] = set()
    if q_plain.strip():
        raw_parts.append(q_plain)
        _merge_times(src.times, _source_times(q_plain))
        src.dates.update(_parse_dates(q_plain))
        q_numbers = _numbers(q_plain)

    for r in tool_results:
        _ingest_result(r, src, raw_parts)

    if prior_tool_results is not None:
        for r in prior_tool_results:
            _ingest_result(r, src, raw_parts)

    if q_numbers:
        exact_floats = {float(eid) for eid in src.exact_ids}
        src.numbers.update(q_numbers - exact_floats)

    src.raw_text = "\n".join(raw_parts)
    return src


def _from_raw_str(raw: str) -> GroundingSources:
    plain = _plain(_URL.sub(" ", raw))
    return GroundingSources(
        raw_text=plain,
        exact_ids=set(),
        numbers=_numbers(plain),
        times=_source_times(plain),
        dates=_parse_dates(plain),
        states=set(),
        booleans={},
        has_tool_data=bool(plain.strip()),
    )


def _close(
    x: float,
    written: str,
    values: set[float],
    exact_ids: set[int] | None = None,
) -> bool:
    unsigned = written.lstrip("-")
    has_exp = "e" in unsigned.lower()
    whole, _, frac = unsigned.partition(".")

    # Exact-ID match: exact integer equality only — never scaled or rounded.
    if exact_ids and not frac and not has_exp:
        try:
            if int(written) in exact_ids:
                return True
        except ValueError:
            pass

    if has_exp:
        tol = max(abs(x) * 1e-3, 1e-9)
    elif frac:
        tol = 0.5 * 10 ** -len(frac) + 1e-9
    else:
        if abs(x) < 100:
            tol = 0.5 + 1e-9
        else:
            digits = whole.lstrip("0") or "0"
            trailing_zeros = len(digits) - len(digits.rstrip("0"))
            tol = min(0.5 * 10 ** trailing_zeros, abs(x) * 0.01) + 1e-9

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


def _zones_of(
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


def _clause_prefix(text: str, pos: int) -> str:
    """Return the portion of the current clause immediately preceding `pos`."""
    start = max(0, pos - 60)
    chunk = text[start:pos]
    parts = _CLAUSE_SPLIT.split(chunk)
    return parts[-1] if parts else ""


def _is_negated_or_conditional(text: str, pos: int) -> bool:
    prefix = _clause_prefix(text, pos)
    return bool(_PRECEDING_NEGATION.search(prefix) or _PRECEDING_CONDITIONAL.search(prefix))


def _check_states_and_booleans(text: str, src: GroundingSources) -> list[str]:
    bad: list[str] = []
    flagged_states: set[str] = set()

    def _flag_state(state: str) -> None:
        tag = f"state={state}"
        if tag not in flagged_states:
            flagged_states.add(tag)
            bad.append(tag)

    # 1. Explicit RC state assertions when tool returned state(s) or running=={False}
    running_vals = src.booleans.get("running", set())
    running_explicitly_false = running_vals == {False} and "RUNNING" not in src.states

    if src.states or running_explicitly_false:
        state_matches: list[tuple[int, str]] = []
        for rx in (_STATE_KV, _STATE_COPULA_UPPER, _STATE_IN_PHRASE):
            for m in rx.finditer(text):
                if _is_negated_or_conditional(text, m.start()):
                    continue
                state_matches.append((m.start(), m.group("state").upper()))
        for m in _RUNNING_COPULA.finditer(text):
            if _is_negated_or_conditional(text, m.start()):
                continue
            state_matches.append((m.start(), "RUNNING"))

        state_matches.sort(key=lambda item: item[0])
        for _, claimed in state_matches:
            if src.states:
                if claimed not in src.states:
                    _flag_state(claimed)
            elif claimed == "RUNNING" and running_explicitly_false:
                _flag_state("RUNNING")

    # 2. Tracked boolean consistency checks (only when tool observed a single boolean value)
    for key, patterns in _BOOL_PATTERNS.items():
        observed = src.booleans.get(key)
        if not observed or len(observed) != 1:
            continue
        truth = next(iter(observed))
        for claimed_val, rx, guard in patterns:
            if claimed_val == truth:
                continue
            for m in rx.finditer(text):
                if guard and _is_negated_or_conditional(text, m.start()):
                    continue
                # Avoid duplicate "running=true" if "state=RUNNING" was already flagged
                if key == "running" and claimed_val is True and "state=RUNNING" in flagged_states:
                    continue
                tag = f"{key}={'true' if claimed_val else 'false'}"
                if tag not in bad:
                    bad.append(tag)
                break

    return bad


def ungrounded(answer: str, sources: GroundingSources | str) -> list[str]:
    """Numbers, exact IDs, dates, clock times, states, and booleans unsupported by `sources`."""
    src = _from_raw_str(sources) if isinstance(sources, str) else sources
    text = _plain(answer)
    src_times = src.times
    src_dates = src.dates
    values = src.numbers
    exact_ids = src.exact_ids
    src_secs = {abs(v) for v in values}
    bad: list[str] = []
    used: list[tuple[int, int]] = []

    for m in TIME.finditer(text):
        used.append(m.span())
        h, mm, ss, z = int(m[1]), m[2], m[3], _zone(m[4])
        zones = _zones_of(src_times, h, mm, ss)
        hit = bool(zones) or (any(k[0] == h and k[1] == mm for k in src_times) and ss is None)
        if hit and z and z not in zones:
            bad.append(m[0].strip())  # right clock time, wrong zone label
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
        h_raw = m.group("h")
        m_raw = m.group("m") or m.group("m2")
        s_raw = m.group("s") or m.group("s2")
        parts_present = sum(x is not None for x in (h_raw, m_raw, s_raw))
        if parts_present < 2:
            continue  # single-unit durations ("15.7 min") are checked by NUMBER + SCALES
        used.append(m.span())
        h_v, m_v, s_v = int(h_raw or 0), int(m_raw or 0), int(s_raw or 0)
        total = h_v * 3600 + m_v * 60 + s_v
        tol = 1 if s_raw is not None else 60
        colon_exact = (
            f"{h_v:02d}:{m_v:02d}:{s_v:02d}" in src.raw_text
            or f"{h_v}:{m_v:02d}:{s_v:02d}" in src.raw_text
        )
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
        if not _close(x, written, values, exact_ids):
            bad.append(m[0])

    bad.extend(_check_states_and_booleans(text, src))
    return bad


def _table_index_spans(text: str) -> list[tuple[int, int]]:
    """Spans of a table's row-number column: first cells that count 1, 2, 3 ... in order.

    A first column holding real values (run numbers, counts) does not count 1..n and stays checked.
    """
    spans: list[tuple[int, int]] = []
    run: list[re.Match[str]] = []
    last_line = None
    for m in TABLE_INDEX.finditer(text):
        line = text.count("\n", 0, m.start())
        if run and last_line is not None and line != last_line + 1:
            spans += _counting(run)
            run = []
        run.append(m)
        last_line = line
    spans += _counting(run)
    return spans


def _counting(rows: list[re.Match[str]]) -> list[tuple[int, int]]:
    if rows and [int(m[1]) for m in rows] == list(range(1, len(rows) + 1)):
        return [m.span(1) for m in rows]
    return []


def _duration(h: int, m: int, s: int, has_s: bool, secs: set[float]) -> bool:
    """'00:15:42' or '15:42' written for a duration the tools gave in seconds."""
    cands = {h * 3600 + m * 60 + s} if has_s else {h * 3600 + m * 60, h * 60 + m}
    return any(abs(c - v) <= 1 for c in cands for v in secs)
