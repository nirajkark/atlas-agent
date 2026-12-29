"""Client-side raw user-text hygiene and tiered Unicode inspection (zero I/O, zero LLM imports).

`normalize_user_text` preserves exact backward-compatible typography normalization.
`inspect_and_clean_user_text` adds Tier 0 Unicode smuggling/BiDi/flood detection
while silently stripping stray benign BOM / zero-width chars before normalization.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_UNICODE_HYGIENE_TABLE = str.maketrans(
    {
        "\u00a0": " ",  # NO-BREAK SPACE
        "\u2007": " ",  # FIGURE SPACE
        "\u2009": " ",  # THIN SPACE
        "\u202f": " ",  # NARROW NO-BREAK SPACE
        "\u200b": " ",  # ZERO WIDTH SPACE
        "\ufeff": " ",  # ZERO WIDTH NO-BREAK SPACE / BOM
        "\u2018": "'",  # LEFT SINGLE QUOTATION MARK
        "\u2019": "'",  # RIGHT SINGLE QUOTATION MARK
        "\u02bc": "'",  # MODIFIER LETTER APOSTROPHE
        "\u2032": "'",  # PRIME
        "\u2010": "-",  # HYPHEN
        "\u2011": "-",  # NON-BREAKING HYPHEN
        "\u2012": "-",  # FIGURE DASH
        "\u2013": "-",  # EN DASH
        "\u2014": "-",  # EM DASH
        "\u2015": "-",  # HORIZONTAL BAR
        "\u2212": "-",  # MINUS SIGN
    }
)

_BIDI_OVERRIDE_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
_TAG_BLOCK_RE = re.compile(r"[\U000e0000-\U000e007f]")
_INVISIBLE_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u200e\u200f\u061c]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_STRIP_SAFE_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200c\u200d\u2060\ufeff\u200e\u200f\u061c\U000e0000-\U000e007f]"
)


@dataclass(frozen=True)
class UnicodeInspectionResult:
    """Result of Tier 0 Unicode smuggling inspection and cleaning."""

    cleaned: str
    blocked: bool
    reason: str | None
    stripped_count: int


def normalize_user_text(text: str) -> str:
    """Normalize copy-pasted Unicode typography and line endings in raw user input.

    - Normalizes `\\r\\n` and `\\r` to `\\n`.
    - Replaces non-breaking, thin, figure, narrow, and zero-width spaces with ASCII space.
    - Replaces curly/typographic apostrophes with ASCII `'`.
    - Replaces Unicode hyphens, dashes, and minus signs with ASCII `-`.
    - Preserves possessives (`'s`), casing, newlines, and Markdown table pipes (`|`).
    """
    return text.replace("\r\n", "\n").replace("\r", "\n").translate(_UNICODE_HYGIENE_TABLE)


def inspect_and_clean_user_text(text: str) -> UnicodeInspectionResult:
    """Inspect raw user text for BiDi/Tag-block/invisible-char attacks, then clean it.

    Hard-blocks on:
    - Any BiDi override/isolate char (`\\u202a-\\u202e`, `\\u2066-\\u2069`)
    - Unicode Tag-block smuggling (`>= 4` chars in `\\U000e0000-\\U000e007f`)
    - Invisible/zero-width flooding (`> 10` chars, or `>= 3` chars exceeding 10% of raw length)
    - Non-empty input reducing to empty/whitespace after stripping invisible/control chars

    Silently strips stray benign BOM / zero-width chars (e.g. from browser/Confluence copy-paste)
    before running `normalize_user_text` so split tokens like `08\\u200b:00` re-join as `08:00`.
    """
    if not text:
        return UnicodeInspectionResult(cleaned="", blocked=False, reason=None, stripped_count=0)

    bidi_matches = _BIDI_OVERRIDE_RE.findall(text)
    if bidi_matches:
        return UnicodeInspectionResult(
            cleaned="",
            blocked=True,
            reason="bidi_override",
            stripped_count=len(bidi_matches),
        )

    tag_matches = _TAG_BLOCK_RE.findall(text)
    if len(tag_matches) >= 4:
        return UnicodeInspectionResult(
            cleaned="",
            blocked=True,
            reason="unicode_tag_smuggling",
            stripped_count=len(tag_matches),
        )

    invisible_matches = _INVISIBLE_RE.findall(text)
    inv_count = len(invisible_matches)
    if inv_count > 10 or (inv_count >= 3 and inv_count / len(text) > 0.10):
        return UnicodeInspectionResult(
            cleaned="",
            blocked=True,
            reason="invisible_char_flood",
            stripped_count=inv_count,
        )

    stripped_text, stripped_count = _STRIP_SAFE_RE.subn("", text)
    cleaned = normalize_user_text(stripped_text)
    if stripped_count > 0 and not cleaned.strip():
        return UnicodeInspectionResult(
            cleaned="",
            blocked=True,
            reason="empty_after_strip",
            stripped_count=stripped_count,
        )

    return UnicodeInspectionResult(
        cleaned=cleaned,
        blocked=False,
        reason=None,
        stripped_count=stripped_count,
    )


__all__ = [
    "UnicodeInspectionResult",
    "inspect_and_clean_user_text",
    "normalize_user_text",
]
