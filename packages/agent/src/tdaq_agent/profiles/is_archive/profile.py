"""Headless Process 2 agent profile for archived ATLAS TDAQ IS data via P-BEAST.

Shared by `apps/cli`, `evals`, and future FastAPI (`apps/api`) / orchestrator apps.
Strictly isolated from Process 1 (`tdaq_is_archive`, `tdaq_server_core`) and terminal I/O (`readline`).
"""

from __future__ import annotations

import os
import pathlib
import sys
from collections.abc import Sequence
from typing import Any

from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

from tdaq_agent.bridge import mcp_tools
from tdaq_agent.events import EventSink
from tdaq_agent.factory import (
    DEFAULT_BASE_URL,
    AgentConfig,
    build_agent,
    default_grounding_mode,
    run_turn,
)
from tdaq_agent.keys import default_env_files
from tdaq_agent.keys import load_key as _load_key
from tdaq_agent.loop import Policy, Result
from tdaq_agent.registry import McpServerConfig, build_transport
from tdaq_agent.session import MAX_HISTORY_TURNS
from tdaq_agent.session import record_history_turn as _record_history_turn
from tdaq_agent.trace import Trace
from tdaq_contracts import VocabularyId
from tdaq_guardrails.pipeline import GuardrailPipeline
from tdaq_guardrails.policy import (
    BehavioralRule,
    GroundingSpec,
    PolicySpec,
    TemporalPolicy,
    ToolBoundarySpec,
)

from .prompt import SYSTEM_PROMPT, VOCABULARY

HERE = pathlib.Path(__file__).resolve().parent
AIGW_URL = DEFAULT_BASE_URL
PROFILES: tuple[str, ...] = ("full", "run_control")

POLICY_SPEC = PolicySpec(
    service_id="is_archive",
    source_name="P-BEAST",
    scope_description="Archived ATLAS TDAQ IS history via P-BEAST.",
    out_of_scope_redirects=(
        "Current live values -> is_live",
        "Command sender/logs -> Run Control logs, ERS, or Access Manager",
        "Configuration -> OKS",
    ),
    no_tool_hint=(
        "Every fact about archived data must come from a tool. Call the right tool with valid "
        "arguments, or, if the partition or time zone is missing, ask the user."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    temporal=TemporalPolicy(
        require_explicit_timezone=True,
        max_window_seconds=7200,
        allow_prior_turn_grounding=True,
        stamp_live_snapshot=False,
    ),
    grounding=GroundingSpec(
        enabled=True,
        state_vocabularies=(VocabularyId.RC_FSM,),
        extra_states=frozenset({"STOPPED"}),
        exact_id_keys=frozenset({"run_number", "lumiblock", "pid", "http_status"}),
        bool_keys=frozenset({"fault", "busy", "recording_enabled", "running", "ready4physics"}),
    ),
    tool_boundary=ToolBoundarySpec(
        read_only=True,
        heavy_tools=frozenset(
            {
                "get_partition_snapshot",
                "get_state_transitions",
                "get_series",
                "get_rates_over_window",
            }
        ),
    ),
    behavioral_rules=(
        BehavioralRule(
            id="no_root_cause_speculation",
            description=(
                "Report archived transitions and metrics without speculating on "
                "unrecorded root causes."
            ),
        ),
        BehavioralRule(
            id="no_operational_advice",
            description=(
                "Report archived observations only; never recommend or execute control actions."
            ),
        ),
    ),
)


def build_policy_spec(*, grounding: str | None = None) -> PolicySpec:
    """Return a `PolicySpec` for archived IS with lazy grounding mode resolution."""
    mode = grounding if grounding is not None else default_grounding_mode()
    if mode == "off":
        return POLICY_SPEC.model_copy(
            update={"grounding": POLICY_SPEC.grounding.model_copy(update={"enabled": False})}
        )
    return POLICY_SPEC


def build_policy(*, grounding: str | None = None) -> Policy:
    """Build a fresh per-session `Policy` for archived IS backed by `POLICY_SPEC`."""
    mode = grounding if grounding is not None else default_grounding_mode()
    return Policy.from_spec(build_policy_spec(grounding=mode), grounding=mode)


def server_config(
    profile: str = "full",
    *,
    mcp_url: str | None = None,
) -> McpServerConfig:
    """Build an `McpServerConfig` for either Streamable HTTP (`mcp_url`) or local `stdio`."""
    if mcp_url is not None:
        return McpServerConfig(name="is_archive", transport="http", url=mcp_url)
    env = {
        k: os.environ[k]
        for k in ("PBEAST_URL", "PBEAST_CA_BUNDLE", "TDAQ_SERVER_LOG")
        if k in os.environ
    }
    args = ["-m", "tdaq_is_archive.server", "--transport", "stdio"]
    if profile != "full":
        args.extend(["--profile", profile])
    return McpServerConfig(
        name="is_archive",
        transport="stdio",
        command=sys.executable,
        args=args,
        env=env,
    )


def server_transport(
    profile: str = "full",
    *,
    mcp_url: str | None = None,
) -> StdioTransport | StreamableHttpTransport:
    """Create a `fastmcp.Client` transport for `tdaq_is_archive.server` (stdio or HTTP)."""
    return build_transport(server_config(profile=profile, mcp_url=mcp_url))


def env_files(*, repo_root: pathlib.Path | None = None) -> tuple[pathlib.Path, ...]:
    """Return `.env` search order: repo root `.env`, then `services/is_archive/.env` (never sibling)."""
    root = (
        repo_root.resolve()
        if repo_root is not None
        else default_env_files(service_dir=HERE)[0].parent
    )
    return default_env_files(service_dir=root / "services" / "is_archive", repo_root=root)


def load_key(*, repo_root: pathlib.Path | None = None) -> str:
    """Load `AIGW_API_KEY` from env, repo root `.env`, or `services/is_archive/.env` only."""
    return _load_key(*env_files(repo_root=repo_root))


def build(
    model: str,
    tools: Sequence[Any],
    *,
    verbose: bool = False,
    seed: int | None = 0,
    system_prompt: str = SYSTEM_PROMPT,
    api_key: str | None = None,
    on_event: EventSink | None = None,
) -> Any:
    """Build a stateless LangGraph agent for archived IS."""
    config = AgentConfig(
        model=model,
        api_key=api_key if api_key is not None else load_key(),
        base_url=AIGW_URL,
        seed=seed,
        verbose=verbose,
        on_event=on_event,
    )
    return build_agent(config, tools, system_prompt=system_prompt)


async def answer_result(
    agent: Any,
    question: str,
    trace: Trace | None = None,
    history: Sequence[dict[str, Any]] | None = None,
    *,
    prior_tool_results: Sequence[object] | None = None,
    policy: Policy | None = None,
    on_event: EventSink | None = None,
    guardrails: GuardrailPipeline | None = None,
) -> Result:
    """Run one guarded archived-IS turn with optional trace, prior tool dicts, and event sink."""
    return await run_turn(
        agent,
        question,
        policy if policy is not None else build_policy(),
        trace=trace,
        history=history,
        prior_tool_results=prior_tool_results,
        on_event=on_event,
        guardrails=guardrails,
    )


async def answer(
    agent: Any,
    question: str,
    trace: Trace | None = None,
    history: Sequence[dict[str, Any]] | None = None,
    *,
    prior_tool_results: Sequence[object] | None = None,
    policy: Policy | None = None,
    on_event: EventSink | None = None,
    guardrails: GuardrailPipeline | None = None,
) -> str:
    return (
        await answer_result(
            agent,
            question,
            trace=trace,
            history=history,
            prior_tool_results=prior_tool_results,
            policy=policy,
            on_event=on_event,
            guardrails=guardrails,
        )
    ).text


def record_history_turn(
    history: list[dict[str, str]],
    question: str,
    reply: str,
    *,
    blocked: bool = False,
) -> bool:
    """Append `(question, reply)` to `history` without live-snapshot stamping."""
    return _record_history_turn(
        history,
        question,
        reply,
        stamp_live=False,
        max_turns=MAX_HISTORY_TURNS,
        blocked=blocked,
    )


__all__ = [
    "AIGW_URL",
    "HERE",
    "MAX_HISTORY_TURNS",
    "POLICY_SPEC",
    "PROFILES",
    "SYSTEM_PROMPT",
    "VOCABULARY",
    "answer",
    "answer_result",
    "build",
    "build_policy",
    "build_policy_spec",
    "env_files",
    "load_key",
    "mcp_tools",
    "record_history_turn",
    "server_config",
    "server_transport",
]
