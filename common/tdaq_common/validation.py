"""Reusable input validation shared by all DAQ MCP servers and agents (DAQ-WP2).

Provides:
- Empty / placeholder argument rejection before any backend HTTP call.
- Case-insensitive name matching against live lists (partitions, IS servers, IS classes).
- Detection of accidental table pastes, greetings, and meta/help questions so the agent
  asks the user or explains its tools instead of firing dummy tool calls.
"""

from __future__ import annotations

import os
import re
import select
import sys
from collections.abc import Sequence

try:
    import readline  # enables arrow keys, line editing & bracketed paste on POSIX TTYs
    readline.parse_and_bind("set enable-bracketed-paste on")
except Exception:
    pass

_ANGLE_PLACEHOLDER = re.compile(r"^<[^<>]+>$")
_PLACEHOLDER_WORDS = frozenset({
    "example", "dummy", "placeholder", "none", "null", "n/a", "na", "todo",
    "xxx", "...", "your_partition", "your_server", "your_class", "your_object",
    "partition_name", "server_name", "class_name", "object_name",
})

# Accidental table or terminal-transcript paste (e.g. "| 4 | 2025-07-11 | ... |" or "[llm] ...").
_TABLE_ROW = re.compile(r"^\s*>?\s*\|.*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*>?\s*\|[\s:|-]+\|\s*$")
_LOG_LINE = re.compile(r"^\s*(?:\[(?:llm|tool|pbeast|webis)\]\s|>\s*>)")
_PROMPT_LINE = re.compile(r"^\s*>\s+\S")
_QUESTION_LINE = re.compile(
    r"\?\s*$|^\s*(?:what|which|when|where|who|why|how|is|are|was|were|did|do|does|"
    r"can|could|list|show|give|get|check|find|tell|explain|compare)\b",
    re.I,
)

# Questions asking about the assistant or its tools (should be answered without live calls).
_TOOL_META = re.compile(
    r"\b(?:what|which|list|show|tell|explain|describe)\b.{0,40}\btools?\b"
    r"|\btools?\b.{0,30}\b(?:available|have|exist|for|do|needed|used)\b"
    r"|\bwhat\s+(?:is|does)\s+`?[a-z]+_[a-z_]+`?\s+(?:do|for|needed\s+for|used\s+for)\b"
    r"|\bwhat\s+can\s+you\s+do\b|\bhow\s+do\s+i\s+use\s+you\b|^\s*help\s*\??\s*$",
    re.I | re.S,
)

# Short non-TDAQ greetings / introductions / acknowledgements (e.g. "I am Luigi", "hello").
_GREETING = re.compile(
    r"^\s*(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|thanks?|thank\s+you|"
    r"ok(?:ay)?|bye|goodbye|i\s+am\s+[a-z][a-z .'-]{0,30}|i'm\s+[a-z][a-z .'-]{0,30}|"
    r"my\s+name\s+is\s+[a-z][a-z .'-]{0,30})[.!?\s]*$",
    re.I,
)


def is_placeholder(value: str) -> bool:
    """True when `value` looks like an empty or dummy placeholder argument."""
    s = value.strip()
    if not s:
        return True
    if _ANGLE_PLACEHOLDER.fullmatch(s):
        return True
    return s.lower() in _PLACEHOLDER_WORDS


def validate_required_arg(value: object, field_name: str) -> tuple[str | None, dict | None]:
    """Ensure a required string argument is non-empty and not a placeholder."""
    if not isinstance(value, str) or not value.strip():
        return None, {
            "available": False,
            "reason": f"{field_name}_required",
            "detail": f"Missing required parameter '{field_name}'. Ask the user to specify it.",
        }
    cleaned = value.strip()
    if is_placeholder(cleaned):
        return None, {
            "available": False,
            "reason": f"invalid_{field_name}",
            "detail": (f"Refused placeholder value {cleaned!r} for '{field_name}'. "
                       "Ask the user for the real value."),
        }
    return cleaned, None


def _plural(kind: str) -> str:
    return f"{kind}es" if kind.endswith(("s", "x", "z", "ch", "sh")) else f"{kind}s"


def match_against_list(
    requested: object,
    valid_names: Sequence[str],
    kind: str,
    *,
    max_shown: int = 50,
    extra: dict | None = None,
) -> tuple[str | None, dict | None]:
    """Validate `requested` against `valid_names`, ignoring case.

    Returns `(canonical_name, None)` on match, or `(None, error_dict)` listing the real names.
    """
    plural = _plural(kind)
    if not isinstance(requested, str) or not requested.strip():
        return None, {
            "available": False,
            "reason": f"{kind}_required",
            "detail": f"No {kind} was specified. Ask the user to choose one of the available {plural}.",
            f"available_{plural}": list(valid_names[:max_shown]),
            "total_available": len(valid_names),
            "truncated": len(valid_names) > max_shown,
            **(extra or {}),
        }

    cleaned = requested.strip()
    if cleaned in valid_names:
        return cleaned, None

    lower = cleaned.lower()
    matches = [n for n in valid_names if n.lower() == lower]
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, {
            "available": False,
            "reason": f"ambiguous_{kind}",
            "detail": (f"{kind.capitalize()} {cleaned!r} matches multiple names ({matches}). "
                       "Ask the user which exact one they mean."),
            f"available_{plural}": matches,
            **(extra or {}),
        }

    reason_prefix = "Refused placeholder" if is_placeholder(cleaned) else f"Unknown {kind}"
    return None, {
        "available": False,
        "reason": f"invalid_{kind}",
        "detail": (f"{reason_prefix} {cleaned!r}: not found in available {plural}. "
                   f"Ask the user to specify a valid {kind}."),
        f"available_{plural}": list(valid_names[:max_shown]),
        "total_available": len(valid_names),
        "truncated": len(valid_names) > max_shown,
        **(extra or {}),
    }


def is_pasted_table(text: str) -> bool:
    """True when the user input looks like an accidentally pasted table or terminal transcript."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    # Single-line pipe table row or agent debug log line (e.g. "[tool] ..." / "| 4 | ... |").
    if len(lines) == 1:
        return bool(_TABLE_ROW.match(lines[0]) or _TABLE_SEP.match(lines[0]) or _LOG_LINE.match(lines[0]))
    # Pasted terminal session transcript (contains [llm]/[tool]/[pbeast]/[webis] or multiple "> " prompts).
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


def read_terminal_input(prompt: str = "\n> ", paste_drain_s: float = 0.05) -> str:
    """Read one user message from the terminal, coalescing a multi-line paste into ONE string.

    Plain `input()` reads one line per loop iteration, so pasting a 20-line table or terminal
    output executes 20 separate prompts autonomously. When stdin is a TTY, draining any remaining
    bytes buffered in fd 0 via `select` + `os.read` captures the entire paste as a single message
    (without desynchronizing GNU readline and Python's TextIOWrapper buffer).
    """
    first = input(prompt)
    try:
        if not sys.stdin.isatty():
            return first.strip()
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return first.strip()

    chunks: list[bytes] = []
    while True:
        try:
            ready, _, _ = select.select([fd], [], [], paste_drain_s)
        except (OSError, ValueError):
            break
        if not ready:
            break
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)

    if not chunks:
        return first.strip()
    extra = b"".join(chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
    return (first + "\n" + extra).strip()


def is_tool_meta_question(question: str) -> bool:
    """True when the user is asking what tools exist or what they are for."""
    return bool(_TOOL_META.search(question))


def is_greeting_or_chitchat(question: str) -> bool:
    """True when the message is a short greeting/introduction with no data query."""
    return bool(_GREETING.fullmatch(question.strip()))
