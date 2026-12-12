"""Incident timeline (upgrade plan A1): what happened, in time order, from several series.

The timeline gives the order of recorded changes, never their causes: two events close in
time are not evidence that one led to the other.
"""

from dataclasses import dataclass, field
from datetime import datetime

# Order of kinds at the same instant: outside conditions first, then the run, then its signals.
KINDS = ("beam", "run", "state", "fault", "error", "rate", "stop_reason")


@dataclass(frozen=True)
class Event:
    time: datetime
    kind: str
    text: str
    detail: dict = field(default_factory=dict)


def ordered(events: list[Event]) -> list[Event]:
    """Events by time; at the same instant by KINDS, then by text, so the order is stable."""
    return sorted(events, key=lambda e: (e.time, KINDS.index(e.kind), e.text))
