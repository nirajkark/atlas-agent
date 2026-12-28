"""Client-side raw user-text hygiene (zero I/O, zero LLM imports).

Normalizes copy-pasted Unicode typography (non-breaking/thin/zero-width spaces,
typographic apostrophes, Unicode dashes/minus signs, and CRLF/CR line endings)
before pre-LLM input gates and LLM prompting, without altering semantics,
case, possessives, newlines, or Markdown table syntax.
"""

from __future__ import annotations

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


def normalize_user_text(text: str) -> str:
    """Normalize copy-pasted Unicode typography and line endings in raw user input.

    - Normalizes `\\r\\n` and `\\r` to `\\n`.
    - Replaces non-breaking, thin, figure, narrow, and zero-width spaces with ASCII space.
    - Replaces curly/typographic apostrophes with ASCII `'`.
    - Replaces Unicode hyphens, dashes, and minus signs with ASCII `-`.
    - Preserves possessives (`'s`), casing, newlines, and Markdown table pipes (`|`).
    """
    return text.replace("\r\n", "\n").replace("\r", "\n").translate(_UNICODE_HYGIENE_TABLE)


__all__ = ["normalize_user_text"]
