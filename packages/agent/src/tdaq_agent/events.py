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
    """Emitted whenever a pre-LLM gate, tool check, retry, or post-LLM check fires."""

    check: str
    detail: str = ""
    stage: str = ""
    tier: int = 1
    failure_class: str = ""
    action: str = ""
    shadow: bool = False


@dataclass(frozen=True)
class GuardrailJudgeEvent:
    """Emitted whenever a Tier 2 semantic guardrail judge is invoked."""

    stage: str
    model: str
    dimensions: tuple[str, ...] = ()
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    structured_mode: str = "json_schema"
    action: str = "allow"
    shadow: bool = False
    error: str | None = None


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
    | GuardrailJudgeEvent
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
        elif isinstance(event, GuardrailJudgeEvent):
            suffix = ""
            if event.shadow:
                suffix += " [shadow]"
            if event.error:
                suffix += f" error={event.error}"
            self._emit(
                f"   [guardrail-judge] stage={event.stage} model={event.model} "
                f"action={event.action} tokens={event.total_tokens} "
                f"latency={event.latency_ms:.0f}ms{suffix}"
            )


__all__ = [
    "ConsoleEventSink",
    "EventSink",
    "GuardrailJudgeEvent",
    "GuardrailTriggeredEvent",
    "LlmRequestEvent",
    "ToolFinishedEvent",
    "ToolStartedEvent",
    "TurnCompletedEvent",
    "TurnEvent",
]
