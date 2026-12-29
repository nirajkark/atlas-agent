"""Typed turn events and sink abstractions for CLI, FastAPI SSE, and UI instrumentation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LlmRequestEvent:
    """Emitted right before an LLM request is dispatched to the AI Gateway."""

    timestamp_utc: str
    cern_local: str
    model: str


@dataclass(frozen=True)
class ToolStartedEvent:
    """Emitted immediately before an MCP tool invocation begins."""

    tool: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ToolFinishedEvent:
    """Emitted after an MCP tool invocation completes, including popped backend debug queries."""

    tool: str
    args: dict[str, Any]
    seconds: float
    available: bool | None
    queries: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class GuardrailTriggeredEvent:
    """Emitted whenever a pre-LLM gate, retry check, or post-LLM grounding check fires."""

    check: str
    detail: str = ""


@dataclass(frozen=True)
class TurnCompletedEvent:
    """Emitted once at the end of every `loop.run()` turn."""

    checks: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)


TurnEvent = (
    LlmRequestEvent
    | ToolStartedEvent
    | ToolFinishedEvent
    | GuardrailTriggeredEvent
    | TurnCompletedEvent
)

EventSink = Callable[[TurnEvent], None]


class ConsoleEventSink:
    """Default CLI `-v` event sink preserving the existing stdout format."""

    def __init__(self, output_fn: Callable[[str], None] | None = None) -> None:
        self._output_fn = output_fn

    def _emit(self, line: str) -> None:
        if self._output_fn is not None:
            self._output_fn(line)
        else:
            print(line)

    def __call__(self, event: TurnEvent) -> None:
        if isinstance(event, LlmRequestEvent):
            self._emit(
                f"   [llm] {event.timestamp_utc} ({event.cern_local}) "
                f"request -> model={event.model}"
            )
        elif isinstance(event, ToolStartedEvent):
            self._emit(f"   [tool] {event.tool}({event.args})")
        elif isinstance(event, ToolFinishedEvent):
            for q in event.queries:
                svc = q.get("service", "http")
                url = q.get("url", "")
                self._emit(f"   [{svc}] GET {url}")
            self._emit(f"   [tool] {event.tool} answered in {event.seconds:.1f} s")


__all__ = [
    "ConsoleEventSink",
    "EventSink",
    "GuardrailTriggeredEvent",
    "LlmRequestEvent",
    "ToolFinishedEvent",
    "ToolStartedEvent",
    "TurnCompletedEvent",
    "TurnEvent",
]
