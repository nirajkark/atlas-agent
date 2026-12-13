"""Now vs past: which half a tool belongs to, what a question asks about, and checks on replies.

The combined server names DAQ-1's tools now_* (current values in IS) and DAQ-2's past_*
(archived values in P-BEAST, which lags behind real time). Everything here is plain text work:
no network, no model.
"""

from collections.abc import Iterable

NOW, PAST = "now", "past"
PREFIXES = {NOW: "now_", PAST: "past_"}


def side_of(tool: str) -> str | None:
    """'now' for now_* tools, 'past' for past_* tools, None for anything else."""
    for side, prefix in PREFIXES.items():
        if tool.startswith(prefix):
            return side
    return None


def sides_used(calls: Iterable) -> set[str]:
    """The halves reached by a list of tool calls (names, or trace entries with a 'tool' key)."""
    out = set()
    for c in calls:
        side = side_of(c["tool"] if isinstance(c, dict) else c)
        if side:
            out.add(side)
    return out
