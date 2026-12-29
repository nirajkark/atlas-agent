"""Terminal-free session state, history retention, and multi-user session store primitives.

Must never import `readline` or perform terminal I/O so FastAPI/ASGI workers and headless
orchestrators can safely share session management logic with the CLI.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from tdaq_agent.loop import should_save_to_history
from tdaq_guardrails.freshness import stamp_live_snapshot

MAX_HISTORY_TURNS = 6


def record_history_turn(
    history: list[dict[str, str]],
    question: str,
    reply: str,
    *,
    stamp_live: bool = False,
    now: datetime | None = None,
    max_turns: int = MAX_HISTORY_TURNS,
    blocked: bool = False,
) -> bool:
    """Append `(question, reply)` to `history` if safe to retain, capping at `max_turns` turns."""
    if not should_save_to_history(reply, blocked=blocked):
        return False
    stored_reply = stamp_live_snapshot(reply, now=now) if stamp_live else reply
    history.extend(
        [
            {"role": "user", "content": question},
            {"role": "assistant", "content": stored_reply},
        ]
    )
    if len(history) > 2 * max_turns:
        history[:] = history[-2 * max_turns :]
    return True


class ToolResultRingBuffer:
    """Bounded per-turn ring buffer of raw tool JSON dicts for archive grounding (`is_archive`)."""

    def __init__(self, max_turns: int = MAX_HISTORY_TURNS) -> None:
        self._turns: deque[list[dict[str, Any]]] = deque(maxlen=max_turns)

    def append(self, turn_results: Sequence[dict[str, Any]]) -> None:
        dicts = [r for r in turn_results if isinstance(r, dict)]
        if dicts:
            self._turns.append(dicts)

    def flatten(self) -> list[dict[str, Any]]:
        return [item for turn in self._turns for item in turn]

    def clear(self) -> None:
        self._turns.clear()

    def __len__(self) -> int:
        return len(self._turns)


@dataclass
class SessionState:
    """Per-session conversation history and archived tool result ring buffer."""

    history: list[dict[str, str]] = field(default_factory=list)
    tool_ring: ToolResultRingBuffer = field(default_factory=ToolResultRingBuffer)


@runtime_checkable
class SessionStore(Protocol):
    """Protocol for persisting per-session state across turns (in-memory, Redis, SQL, etc.)."""

    def get(self, session_id: str) -> SessionState: ...

    def save(self, session_id: str, state: SessionState) -> None: ...

    def clear(self, session_id: str) -> None: ...


class InMemorySessionStore:
    """Thread-safe in-memory `SessionStore` suitable for single-process FastAPI deployments."""

    def __init__(self, *, max_history_turns: int = MAX_HISTORY_TURNS) -> None:
        self._max_history_turns = max_history_turns
        self._lock = threading.Lock()
        self._sessions: dict[str, SessionState] = {}

    def get(self, session_id: str) -> SessionState:
        with self._lock:
            state = self._sessions.get(session_id)
            if state is not None:
                return state
        return SessionState(tool_ring=ToolResultRingBuffer(max_turns=self._max_history_turns))

    def save(self, session_id: str, state: SessionState) -> None:
        with self._lock:
            self._sessions[session_id] = state

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)


__all__ = [
    "InMemorySessionStore",
    "MAX_HISTORY_TURNS",
    "SessionState",
    "SessionStore",
    "ToolResultRingBuffer",
    "record_history_turn",
]
