"""Pre-LLM input gates: pasted-table detection and missing-timezone enforcement."""

from __future__ import annotations

import re
from collections.abc import Sequence

TABLE_PASTE_REPLY = (
    "It looks like you pasted a table or terminal output without a question. "
    "What would you like me to check?"
)

TIMEZONE_GATE_REPLY = (
    "Please specify whether that time is in CERN local time (Europe/Zurich) or UTC."
)

# Accidental table or terminal-transcript paste (e.g. "| 4 | 2025-07-11 | ... |" or "[llm] ...").
_TABLE_ROW = re.compile(r"^\s*>?\s*\|.*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*>?\s*\|[\s:|-]+\|\s*$")
_LOG_LINE = re.compile(r"^\s*(?:\[(?:llm|tool|pbeast|webis)\]\s|>\s*>)")
_PROMPT_LINE = re.compile(r"^\s*>\s+\S")
_QUESTION_LINE = re.compile(
    r"\?\s*$|^\s*(?:what|which|when|where|who|why|how|is|are|was|were|did|do|does|"
    r"can|could|list|show|give|get|check|find|tell|explain|compare)\b",
    re.IGNORECASE,
)

_CLOCK_COLON = re.compile(
    r"(?:(?<=\d[Tt])|(?<![A-Za-z0-9_.+-]))(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?![\d:])"
)
_CLOCK_AMPM = re.compile(
    r"\b(?:1[0-2]|0?[1-9])(?:[:.][0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)\b",
    re.IGNORECASE,
)
_CLOCK_DOT = re.compile(
    r"\b(?:at|from|to|until|since|around|after|before|between)\s+"
    r"(?:[01]?\d|2[0-3])\.[0-5]\d\b"
    r"(?!\s*(?:%|hz|khz|mhz|gb/s|mb/s|b/s|gev|ms|s|sec|secs|seconds?|"
    r"m|min|mins|minutes?|h|hr|hrs|hours?)\b)",
    re.IGNORECASE,
)
_EXPLICIT_TZ = re.compile(
    r"\b(?:UTC|GMT|CEST|CET|CERN|Geneva|Zurich|Europe/Zurich)\b"
    r"|\d:[0-5]\d(?::[0-5]\d)?(?:\.\d+)?\s*[Zz]\b"
    r"|\+(?:[01]\d|2[0-3]):?[0-5]\d\b"
    r"|(?:\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?|\s|^)"
    r"-(?:[01]\d|2[0-3]):?[0-5]\d\b",
    re.IGNORECASE,
)


def is_pasted_table(text: str) -> bool:
    """True when the user input looks like an accidentally pasted table or terminal transcript."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    # Single-line pipe table row or agent debug log line (e.g. "[tool] ..." / "| 4 | ... |").
    if len(lines) == 1:
        return bool(
            _TABLE_ROW.match(lines[0])
            or _TABLE_SEP.match(lines[0])
            or _LOG_LINE.match(lines[0])
        )
    # Pasted terminal session transcript ([llm]/[tool]/[pbeast]/[webis] or multiple "> " prompts).
    if any(_LOG_LINE.match(ln) for ln in lines):
        return True
    if sum(1 for ln in lines if _PROMPT_LINE.match(ln)) >= 2:
        return True
    table_lines = [ln for ln in lines if _TABLE_ROW.match(ln) or _TABLE_SEP.match(ln)]
    if len(table_lines) < 2:
        return False
    other_lines = [ln for ln in lines if ln not in table_lines]
    # If the user wrote a real question alongside the table, let the agent handle it.
    if any(_QUESTION_LINE.search(ln) for ln in other_lines):
        return False
    return len(table_lines) >= len(other_lines)


def _msg_role(msg) -> str:
    if isinstance(msg, dict):
        return str(msg.get("role") or "")
    return str(getattr(msg, "role", "") or getattr(msg, "type", "") or "")


def _msg_text(msg) -> str:
    if isinstance(msg, dict):
        return str(msg.get("content") or "")
    return str(getattr(msg, "content", "") or "")


def _has_clock_time(text: str) -> bool:
    return bool(
        _CLOCK_COLON.search(text)
        or _CLOCK_AMPM.search(text)
        or _CLOCK_DOT.search(text)
    )


def _has_explicit_timezone(text: str) -> bool:
    return bool(_EXPLICIT_TZ.search(text))


def missing_timezone_gate(question: str, history: Sequence[dict]) -> tuple[str, str] | None:
    """Ask for a timezone before invoking the LLM when `question` gives a bare clock time."""
    if not _has_clock_time(question):
        return None
    if _has_explicit_timezone(question):
        return None
    for msg in list(history)[-4:]:
        if _msg_role(msg) != "user":
            continue
        if _has_explicit_timezone(_msg_text(msg)):
            return None
    return ("timezone_gate", TIMEZONE_GATE_REPLY)
