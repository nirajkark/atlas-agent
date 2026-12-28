"""Pure name normalization and typo-suggestion helpers (zero I/O, zero LLM imports)."""

from __future__ import annotations

import re
from collections.abc import Sequence

_WEIRD_SPACES = re.compile(r"[\u00a0\u2007\u2009\u202f\u200b\ufeff]+")
_UNICODE_APOSTROPHES = re.compile(r"[\u2018\u2019\u02bc\u2032]")
_TRAILING_POSSESSIVE = re.compile(r"'[sS]$")


def clean_unicode_whitespace(value: str) -> str:
    """Replace non-breaking/zero-width Unicode spaces with plain ASCII space and strip."""
    return _WEIRD_SPACES.sub(" ", value).strip()


def clean_unicode_apostrophes(value: str) -> str:
    """Normalize curly/typographic Unicode apostrophes to ASCII `'`."""
    return _UNICODE_APOSTROPHES.sub("'", value)


def strip_possessive(value: str) -> str:
    """Clean Unicode spaces/apostrophes and strip trailing possessive suffixes (`ATLAS's` -> `ATLAS`)."""
    s = clean_unicode_whitespace(value)
    s = clean_unicode_apostrophes(s).strip()
    s = _TRAILING_POSSESSIVE.sub("", s).strip("'").strip()
    return s


normalize_name = strip_possessive


def edit_distance(a: str, b: str) -> int:
    """Pure-Python Levenshtein edit distance between two strings."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def closest_matches(name: str, candidates: Sequence[str], max_distance: int = 2) -> list[str]:
    """Return candidate names within Levenshtein `max_distance` (case-insensitive).

    Guards against noisy suggestions on very short inputs (length < 3).
    """
    target = strip_possessive(name).lower()
    if len(target) < 3:
        return []
    scored: list[tuple[int, str]] = []
    for cand in candidates:
        clow = cand.lower()
        limit = min(max_distance, 1 if min(len(target), len(clow)) <= 3 else max_distance)
        if abs(len(target) - len(clow)) > limit:
            continue
        dist = edit_distance(target, clow)
        if 0 < dist <= limit:
            scored.append((dist, cand))
    scored.sort(key=lambda item: (item[0], item[1].lower()))
    return [cand for _, cand in scored]
