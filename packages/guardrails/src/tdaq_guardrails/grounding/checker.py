"""Top-level `ungrounded()` verifier for Typed Grounding v2."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .extract import GroundingSources, from_raw_str, plain_text, resolve_grounding_sets
from .numbers import HYPHEN_IDENT, NUMBER, SMALL, is_close
from .states import check_states_and_booleans
from .temporal import (
    DATE,
    DATE_SPACED_DMY,
    DATE_WORDS_DMY,
    DATE_WORDS_MDY,
    DURATION_PROSE,
    ISO_OFFSET,
    TIME,
    is_duration,
    parse_dates,
    zone,
    zones_of,
)

if TYPE_CHECKING:
    from ..policy import GroundingSpec

LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
# First cell of a markdown table row ("| 3 | ..."); masked only when the column counts 1, 2, 3 ...
TABLE_INDEX = re.compile(r"^\s*\|\s*(\d{1,3})\s*\|", re.MULTILINE)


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


def ungrounded(
    answer: str,
    sources: GroundingSources | str,
    *,
    spec: GroundingSpec | None = None,
) -> list[str]:
    """Numbers, exact IDs, dates, clock times, states, and booleans unsupported by `sources`."""
    src = from_raw_str(sources) if isinstance(sources, str) else sources
    known_states = resolve_grounding_sets(spec).known_states if spec is not None else None
    text = plain_text(answer)
    src_times = src.times
    src_dates = src.dates
    values = src.numbers
    exact_ids = src.exact_ids
    src_secs = {abs(v) for v in values}
    bad: list[str] = []
    used: list[tuple[int, int]] = []

    for m in TIME.finditer(text):
        used.append(m.span())
        h, mm, ss, z = int(m[1]), m[2], m[3], zone(m[4])
        zones = zones_of(src_times, h, mm, ss)
        hit = bool(zones) or (any(k[0] == h and k[1] == mm for k in src_times) and ss is None)
        if hit and z and z not in zones:
            bad.append(m[0].strip())  # right clock time, wrong zone label
        elif not hit and not is_duration(h, int(mm), int(ss or 0), ss is not None, src_secs):
            bad.append(m[0].strip())

    # Mask ISO UTC offsets (+01:00 / -02:00) so their digits are not checked as numbers.
    for m in ISO_OFFSET.finditer(text):
        used.append(m.span())

    for m in DATE.finditer(text):
        used.append(m.span())
        ds = parse_dates(m[0])
        if ds and not (ds & src_dates):
            bad.append(m[0])

    for rx in (DATE_WORDS_DMY, DATE_WORDS_MDY, DATE_SPACED_DMY):
        for m in rx.finditer(text):
            used.append(m.span())
            ds = parse_dates(m[0] + " 00:00") if rx is DATE_SPACED_DMY else parse_dates(m[0])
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
        if not is_close(x, written, values, exact_ids):
            bad.append(m[0])

    bad.extend(check_states_and_booleans(text, src, known_states=known_states))
    return bad
