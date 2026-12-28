"""Shared TDAQ text sanitization helpers for untrusted external telemetry strings."""

from __future__ import annotations

import html
import re

_BR_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG = re.compile(r"<[^>]+>")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_text(text: str, max_len: int = 400, sep: str = " / ") -> str:
    """Strip HTML tags/entities and control characters from untrusted external telemetry strings."""
    if not isinstance(text, str):
        return text
    cleaned = _BR_TAG.sub("\n", text)
    cleaned = _HTML_TAG.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _CTRL.sub("", cleaned)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    joined = sep.join(line for line in lines if line)
    if len(joined) > max_len:
        return joined[:max_len] + f"... [truncated, {len(joined)} chars]"
    return joined


__all__ = ["sanitize_text"]
