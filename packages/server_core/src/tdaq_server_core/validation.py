"""Pure argument validation shared by all TDAQ MCP servers.

Strictly free of terminal I/O (`readline`, `select`, `sys.stdin`) and LLM imports.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_ANGLE_PLACEHOLDER = re.compile(r"^<[^<>]+>$")
_PLACEHOLDER_WORDS = frozenset({
    "example",
    "dummy",
    "placeholder",
    "none",
    "null",
    "n/a",
    "na",
    "todo",
    "xxx",
    "...",
    "your_partition",
    "your_server",
    "your_class",
    "your_object",
    "partition_name",
    "server_name",
    "class_name",
    "object_name",
})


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
            "detail": (
                f"Refused placeholder value {cleaned!r} for '{field_name}'. "
                "Ask the user for the real value."
            ),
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
            "detail": (
                f"No {kind} was specified. Ask the user to choose one of the available {plural}."
            ),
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
            "detail": (
                f"{kind.capitalize()} {cleaned!r} matches multiple names ({matches}). "
                "Ask the user which exact one they mean."
            ),
            f"available_{plural}": matches,
            **(extra or {}),
        }

    reason_prefix = "Refused placeholder" if is_placeholder(cleaned) else f"Unknown {kind}"
    return None, {
        "available": False,
        "reason": f"invalid_{kind}",
        "detail": (
            f"{reason_prefix} {cleaned!r}: not found in available {plural}. "
            f"Ask the user to specify a valid {kind}."
        ),
        f"available_{plural}": list(valid_names[:max_shown]),
        "total_available": len(valid_names),
        "truncated": len(valid_names) > max_shown,
        **(extra or {}),
    }
