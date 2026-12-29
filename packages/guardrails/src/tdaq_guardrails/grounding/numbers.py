"""Numeric extraction, unit scaling, bounded tolerances, and exact-ID checks."""

from __future__ import annotations

import re

from .temporal import (
    DATE_ISO,
    DATE_SLASH,
    DATE_WORDS_DMY,
    DATE_WORDS_MDY,
    SOURCE_TIME,
)

URL = re.compile(r"https?://\S+", re.IGNORECASE)

# Numbers: optional leading sign (only when not glued to a preceding digit/word), comma/apostrophe
# thousands (NOT plain ASCII space), optional decimal, optional scientific exponent, allowing
# attached units (99999Hz, 500ms, 1.8%), ranges (100-99999), and ratios (100/99999).
NUMBER = re.compile(
    r"(?:(?<![\w.])(-))?"
    r"(?<![\w.])(\d{1,3}(?:[,']\d{3})+|\d+)(\.\d+)?([eE][+-]?\d+)?"
    r"(?![\d:]|\.\d)"
)
# Hyphenated identifiers like "Ready-4-Physics" (distinct from numeric ranges/negatives).
HYPHEN_IDENT = re.compile(r"\b[A-Za-z]+-\d+-[A-Za-z]+\b")
# Unit factors a model may apply to telemetry values (never to exact_ids).
SCALES = (
    1, 1e-3, 1e-6, 1e-9, 1e3, 1e6, 100, 0.01,
    1 / 60, 1 / 3600, 60, 3600,
    1 / 1024, 1 / 1024 ** 2, 1 / 1024 ** 3,
)
SMALL = 2  # 0, 1 and 2 are too common ("2 hours", "1 controller") to check


def extract_numbers(text: str) -> set[float]:
    """Extract signed numeric telemetry values after stripping URLs, dates, and clock times."""
    cleaned = URL.sub(" ", text)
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


def is_close(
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
