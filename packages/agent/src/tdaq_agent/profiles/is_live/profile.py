"""Headless Process 2 agent profile for live ATLAS IS data via Webis.

Shared by `apps/cli`, `evals`, and future FastAPI (`apps/api`) / orchestrator apps.
Strictly isolated from Process 1 (`tdaq_is_live`, `tdaq_server_core`) and terminal I/O (`readline`).
"""

from __future__ import annotations

import json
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
from tdaq_agent.trace import Trace
from tdaq_contracts import VocabularyId
from tdaq_contracts.urls import validate_http_url
from tdaq_guardrails.pipeline import GuardrailPipeline
from tdaq_guardrails.policy import (
    BehavioralRule,
    GroundingSpec,
    PolicySpec,
    TemporalPolicy,
    ToolBoundarySpec,
)

from .prompt import SYSTEM_PROMPT, VOCABULARY, prompt_with_partitions

HERE = pathlib.Path(__file__).resolve().parent
AIGW_URL = DEFAULT_BASE_URL
DEFAULT_WEBIS_URL = "http://127.0.0.1:8080"
PROFILES: tuple[str, ...] = ("full", "run_control")

POLICY_SPEC = PolicySpec(
    service_id="is_live",
    source_name="IS",
    scope_description="Current live ATLAS Information Service (IS) values via Webis.",
    out_of_scope_redirects=(
        "Past/historical IS values -> is_archive",
        "Command sender/logs -> Run Control logs, ERS, or Access Manager",
        "Process details -> PMG",
        "Configuration -> OKS",
    ),
    no_tool_hint=(
        "Every fact about IS must come from a tool. Call the right tool with valid arguments, "
        "or, if the partition or server is missing, ask the user."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    temporal=TemporalPolicy(
        require_explicit_timezone=False,
        allow_prior_turn_grounding=False,
        stamp_live_snapshot=True,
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
        heavy_tools=frozenset({"get_partition_overview", "list_is_objects"}),
    ),
    behavioral_rules=(
        BehavioralRule(
            id="no_operational_advice",
            description=(
                "Report live IS observations only; never recommend or execute control actions."
            ),
        ),
    ),
)


def _resolve_webis_url(webis_url: str | None) -> str:
    raw = (webis_url or os.environ.get("WEBIS_URL") or DEFAULT_WEBIS_URL).strip()
    return validate_http_url(raw).rstrip("/")


def build_policy_spec(*, grounding: str | None = None) -> PolicySpec:
    """Return a `PolicySpec` for live IS with lazy grounding mode resolution."""
    mode = grounding if grounding is not None else default_grounding_mode()
    if mode == "off":
        return POLICY_SPEC.model_copy(
            update={"grounding": POLICY_SPEC.grounding.model_copy(update={"enabled": False})}
        )
    return POLICY_SPEC


def build_policy(*, grounding: str | None = None) -> Policy:
    """Build a fresh per-session `Policy` for live IS backed by `POLICY_SPEC`."""
    mode = grounding if grounding is not None else default_grounding_mode()
    return Policy.from_spec(build_policy_spec(grounding=mode), grounding=mode)


def server_config(
    webis_url: str | None = None,
    *,
    profile: str = "full",
    mcp_url: str | None = None,
) -> McpServerConfig:
    """Build an `McpServerConfig` for either Streamable HTTP (`mcp_url`) or local `stdio`."""
    if mcp_url is not None:
        return McpServerConfig(name="is_live", transport="http", url=mcp_url)
    resolved_url = _resolve_webis_url(webis_url)
    env = {"WEBIS_URL": resolved_url}
    for key in ("WEBIS_TZ", "WEBIS_TIMEOUT", "TDAQ_SERVER_LOG"):
        if key in os.environ:
            env[key] = os.environ[key]
    args = ["-m", "tdaq_is_live.server", "--transport", "stdio"]
    if profile != "full":
        args.extend(["--profile", profile])
    return McpServerConfig(
        name="is_live",
        transport="stdio",
        command=sys.executable,
        args=args,
        env=env,
    )


def server_transport(
    webis_url: str | None = None,
    *,
    profile: str = "full",
    mcp_url: str | None = None,
) -> StdioTransport | StreamableHttpTransport:
    """Create a `fastmcp.Client` transport for `tdaq_is_live.server` (stdio or HTTP)."""
    return build_transport(server_config(webis_url, profile=profile, mcp_url=mcp_url))


def env_files(*, repo_root: pathlib.Path | None = None) -> tuple[pathlib.Path, ...]:
    """Return `.env` search order: repo root `.env`, then `services/is_live/.env` (never sibling)."""
    root = (
        repo_root.resolve()
        if repo_root is not None
        else default_env_files(service_dir=HERE)[0].parent
    )
    return default_env_files(service_dir=root / "services" / "is_live", repo_root=root)


def load_key(*, repo_root: pathlib.Path | None = None) -> str:
    """Load `AIGW_API_KEY` from env, repo root `.env`, or `services/is_live/.env` only."""
    return _load_key(*env_files(repo_root=repo_root))


async def known_partitions(client: Any) -> list[str]:
    """Partition names present in IS when the session starts (`[]` if Webis cannot be read)."""
    try:
        res = await client.call_tool("list_partitions", {})
    except Exception:
        return []
    data = getattr(res, "structured_content", None) or {}
    if not data and getattr(res, "content", None):
        try:
            data = json.loads(res.content[0].text)
        except (ValueError, AttributeError, IndexError):
            data = {}
    names = data.get("partitions") if isinstance(data, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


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
    """Build a stateless LangGraph agent for live IS."""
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
    policy: Policy | None = None,
    on_event: EventSink | None = None,
    guardrails: GuardrailPipeline | None = None,
) -> Result:
    """Run one guarded live-IS turn with optional trace and event sink."""
    return await run_turn(
        agent,
        question,
        policy if policy is not None else build_policy(),
        trace=trace,
        history=history,
        on_event=on_event,
        guardrails=guardrails,
    )


async def answer(
    agent: Any,
    question: str,
    trace: Trace | None = None,
    history: Sequence[dict[str, Any]] | None = None,
    *,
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
            policy=policy,
            on_event=on_event,
            guardrails=guardrails,
        )
    ).text


__all__ = [
    "AIGW_URL",
    "DEFAULT_WEBIS_URL",
    "HERE",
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
    "known_partitions",
    "load_key",
    "mcp_tools",
    "prompt_with_partitions",
    "server_config",
    "server_transport",
]
