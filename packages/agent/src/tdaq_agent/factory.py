"""Stateless, injectable agent factory and per-turn runner for CLI, FastAPI, and evals."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from tdaq_agent.events import ConsoleEventSink, EventSink
from tdaq_agent.loop import (
    MAX_STEPS,
    Policy,
    Result,
    VerboseLLMCallback,
    recursion_limit,
    run,
)
from tdaq_agent.trace import Trace

DEFAULT_BASE_URL = "https://aigw.cern.ch/"


@dataclass(frozen=True)
class AgentConfig:
    """Stateless configuration for constructing a LangGraph TDAQ agent."""

    model: str
    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    temperature: float = 0
    timeout: float = 120
    max_retries: int = 1
    seed: int | None = 0
    verbose: bool = False
    on_event: EventSink | None = None


def default_grounding_mode() -> Literal["mark", "off"]:
    """Read `TDAQ_GROUNDING` lazily at call time (`"mark"` or `"off"`, defaulting to `"mark"`)."""
    raw = os.environ.get("TDAQ_GROUNDING", "mark").strip().lower()
    return "off" if raw == "off" else "mark"


def build_agent(
    config: AgentConfig,
    tools: Sequence[Any],
    *,
    system_prompt: str,
    max_steps: int = MAX_STEPS,
) -> Any:
    """Build a LangGraph agent from explicit `AgentConfig`, tools, and system prompt."""
    kwargs: dict[str, Any] = {
        "model": config.model,
        "base_url": config.base_url,
        "api_key": config.api_key,
        "temperature": config.temperature,
        "timeout": config.timeout,
        "max_retries": config.max_retries,
    }
    if config.seed is not None:
        kwargs["seed"] = config.seed

    sink: EventSink | None = (
        config.on_event
        if config.on_event is not None
        else (ConsoleEventSink() if config.verbose else None)
    )
    if sink is not None:
        kwargs["callbacks"] = [VerboseLLMCallback(config.model, on_event=sink)]

    llm = ChatOpenAI(**kwargs)
    return create_agent(llm, list(tools), system_prompt=system_prompt).with_config(
        recursion_limit=recursion_limit(max_steps)
    )


async def run_turn(
    agent: Any,
    question: str,
    policy: Policy,
    *,
    trace: Trace | None = None,
    history: Sequence[dict[str, Any]] | None = None,
    prior_tool_results: Sequence[object] | None = None,
    on_event: EventSink | None = None,
) -> Result:
    """Execute one guarded agent turn with optional tracing and structured event streaming."""
    if trace is not None:
        trace.start()
    res = await run(
        agent,
        question,
        policy,
        history=list(history) if history is not None else None,
        prior_tool_results=prior_tool_results,
        on_event=on_event,
    )
    if trace is not None:
        trace.write(question, res)
    return res


__all__ = [
    "AgentConfig",
    "DEFAULT_BASE_URL",
    "build_agent",
    "default_grounding_mode",
    "run_turn",
]
