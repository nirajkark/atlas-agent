"""The system prompt of the combined assistant: rules for choosing now_ or past_ tools, then
DAQ-1's rules for current values and DAQ-2's rules for archived values.

DAQ-1's and DAQ-2's own prompts are reused, not copied, so a fix there reaches this assistant.
Their tool names are given the prefix of their half, and the few lines that only make sense in
a single-half assistant ("IS has no history, ask P-BEAST") are dropped.
"""

import re
from collections.abc import Iterable


def prefixed(text: str, names: Iterable[str], prefix: str) -> str:
    """`text` with every bare tool name in `names` written as prefix + name."""
    names = sorted(set(names), key=len, reverse=True)      # longest first: get_rates_at before get_rate
    if not names:
        return text
    pattern = re.compile(r"(?<![\w])(" + "|".join(map(re.escape, names)) + r")(?![\w])")
    return pattern.sub(lambda m: prefix + m[1], text)


def drop_rule(text: str, starts: str) -> str:
    """`text` without the bullet ("- ...") that begins with `starts`, and its indented
    continuation lines. Raises if the bullet is not there, so a reworded source prompt shows up
    as a failing test instead of a silently kept line."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("- " + starts):
            j = i + 1
            while j < len(lines) and lines[j].startswith(" ") and lines[j].strip():
                j += 1
            return "\n".join(lines[:i] + lines[j:])
    raise ValueError(f"no rule starting with {starts!r}")
