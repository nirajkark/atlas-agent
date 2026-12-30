"""Stateless, injectable agent factory, guardrail builder, and per-turn runner."""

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
from tdaq_guardrails.pipeline import GuardrailPipeline
from tdaq_guardrails.policy import GuardrailConfig, PolicySpec
from tdaq_guardrails.types import GuardrailMode, LlmJudgePort

DEFAULT_BASE_URL = "https://aigw.cern.ch/"
DEFAULT_JUDGE_MODEL = "gpt-oss-20b"
DEFAULT_JUDGE_TIMEOUT_S = 8.0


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


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return val if val > 0 else default


def default_guardrail_config() -> GuardrailConfig:
    """Resolve `GuardrailConfig` lazily from environment variables.

    - `TDAQ_GUARDRAILS_MODE`: `off | deterministic | shadow | hybrid` (default `deterministic`;
      if unset and `TDAQ_GROUNDING=off`, defaults to `off`).
    - `TDAQ_JUDGE_MODEL`: default `"gpt-oss-20b"`.
    - `TDAQ_JUDGE_TIMEOUT`: default `8.0` seconds.
    - `TDAQ_GUARDRAILS_FAIL_CLOSED`: default `False`.
    - `max_judge_calls_per_turn`: always defaults to `1` (`PRE_INPUT` only).
    """
    raw_mode = os.environ.get("TDAQ_GUARDRAILS_MODE")
    if raw_mode is None or not raw_mode.strip():
        mode = (
            GuardrailMode.OFF
            if default_grounding_mode() == "off"
            else GuardrailMode.DETERMINISTIC
        )
    else:
        try:
            mode = GuardrailMode(raw_mode.strip().lower())
        except ValueError:
            mode = GuardrailMode.DETERMINISTIC

    judge_model = (os.environ.get("TDAQ_JUDGE_MODEL") or DEFAULT_JUDGE_MODEL).strip()
    if not judge_model:
        judge_model = DEFAULT_JUDGE_MODEL

    return GuardrailConfig(
        mode=mode,
        judge_model=judge_model,
        judge_timeout_s=_env_float("TDAQ_JUDGE_TIMEOUT", DEFAULT_JUDGE_TIMEOUT_S),
        max_judge_calls_per_turn=1,
        fail_closed_on_gateway_error=_env_bool("TDAQ_GUARDRAILS_FAIL_CLOSED", False),
    )


def build_guardrail_pipeline(
    policy_spec: PolicySpec,
    config: GuardrailConfig | None = None,
    *,
    api_key: str | None = None,
    base_url: str = DEFAULT_BASE_URL,
    judge: LlmJudgePort | None = None,
    runtime_secrets: Sequence[str] = (),
    system_prompt: str | None = None,
) -> GuardrailPipeline:
    """Construct a `GuardrailPipeline`, lazily importing `tdaq_guardrails.llm` only when needed.

    In `off` and `deterministic` modes, `tdaq_guardrails.llm` is never imported.
    Automatically adds `api_key` (when provided) to `runtime_secrets` for Gate 4A protection.
    """
    cfg = config if config is not None else default_guardrail_config()
    secrets = list(runtime_secrets)
    if api_key:
        secrets.append(api_key)

    effective_judge: LlmJudgePort | None = judge
    if (
        effective_judge is None
        and cfg.mode in (GuardrailMode.SHADOW, GuardrailMode.HYBRID)
    ):
        from tdaq_guardrails.llm import JudgeClientConfig, OpenAiLlmJudge

        effective_judge = OpenAiLlmJudge(
            JudgeClientConfig(
                model=cfg.judge_model,
                api_key=api_key or "",
                base_url=base_url,
                timeout_s=cfg.judge_timeout_s,
                max_output_tokens=cfg.max_judge_output_tokens,
            )
        )

    return GuardrailPipeline(
        policy_spec,
        cfg,
        judge=effective_judge,
        runtime_secrets=secrets,
        system_prompt=system_prompt,
    )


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
    guardrails: GuardrailPipeline | None = None,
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
        guardrails=guardrails,
    )
    if trace is not None:
        trace.write(question, res)
    return res


__all__ = [
    "AgentConfig",
    "DEFAULT_BASE_URL",
    "DEFAULT_JUDGE_MODEL",
    "DEFAULT_JUDGE_TIMEOUT_S",
    "build_agent",
    "build_guardrail_pipeline",
    "default_grounding_mode",
    "default_guardrail_config",
    "run_turn",
]
