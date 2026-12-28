"""Process 2 CLI agent for archived ATLAS TDAQ IS data via P-BEAST.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP (stdio or HTTP)--> tdaq_is_archive.server --HTTP--> P-BEAST

Strictly isolated from Process 1: never imports `tdaq_is_archive`, `tdaq_is_live`, or
`tdaq_server_core`.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import pathlib
import sys
from collections.abc import Sequence
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

from tdaq_agent.bridge import mcp_tools
from tdaq_agent.events import ConsoleEventSink, EventSink
from tdaq_agent.factory import (
    DEFAULT_BASE_URL,
    AgentConfig,
    build_agent,
    default_grounding_mode,
    run_turn,
)
from tdaq_agent.keys import MissingApiKeyError, default_env_files
from tdaq_agent.keys import load_key as _load_key
from tdaq_agent.loop import Policy, Result
from tdaq_agent.registry import McpServerConfig, build_transport
from tdaq_agent.session import MAX_HISTORY_TURNS
from tdaq_agent.session import record_history_turn as _record_history_turn
from tdaq_agent.trace import Trace
from tdaq_cli import repl
from tdaq_guardrails.input_gates import missing_timezone_gate

from .prompt import SYSTEM_PROMPT, VOCABULARY

HERE = pathlib.Path(__file__).resolve().parent
AIGW_URL = DEFAULT_BASE_URL
DEFAULT_MODEL = repl.DEFAULT_MODEL
PROFILES = ("full", "run_control")


def build_policy(*, grounding: str | None = None) -> Policy:
    """Build a fresh per-session `Policy` for archived IS with lazy grounding mode resolution."""
    return Policy(
        source="P-BEAST",
        no_tool_hint=(
            "Every fact about archived data must come from a tool. Call the right tool with valid "
            "arguments, or, if the partition or time zone is missing, ask the user."
        ),
        malformed_hint="Use exact tool names and valid JSON arguments.",
        grounding=grounding if grounding is not None else default_grounding_mode(),
        pre_check=missing_timezone_gate,
        ground_with_prior=True,
    )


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
        )
    ).text


def record_history_turn(history: list[dict[str, str]], question: str, reply: str) -> bool:
    """Append `(question, reply)` to `history` without live-snapshot stamping."""
    return _record_history_turn(
        history,
        question,
        reply,
        stamp_live=False,
        max_turns=MAX_HISTORY_TURNS,
    )


def _add_service_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument(
        "--profile",
        choices=PROFILES,
        default="full",
        help="MCP server tool profile to load (default: full)",
    )


def build_arg_parser() -> argparse.ArgumentParser:
    return repl.build_arg_parser(
        "Archived ATLAS IS (P-BEAST) agent.",
        default_model=DEFAULT_MODEL,
        extra_args=_add_service_args,
    )


async def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    use_history = repl.history_enabled(args)
    sink: EventSink | None = ConsoleEventSink() if args.verbose else None
    trace = Trace(model=args.model)
    policy = build_policy()

    transport = server_transport(profile=args.profile, mcp_url=args.mcp_url)
    async with Client(transport) as client:
        tools = await mcp_tools(client, args.verbose, trace.record, on_event=sink)
        agent = build(
            args.model,
            tools,
            verbose=args.verbose,
            seed=args.seed,
            on_event=sink,
        )

        if args.question:
            print(await answer(agent, args.question, trace=trace, policy=policy, on_event=sink))
            return

        await repl.run_repl(
            agent,
            policy,
            service_name="is_archive",
            model=args.model,
            use_history=use_history,
            stamp_live=False,
            trace=trace,
            max_history_turns=MAX_HISTORY_TURNS,
            on_event=sink,
        )


def cli_main(argv: Sequence[str] | None = None) -> None:
    """Synchronous console_scripts entrypoint for `tdaq-is-archive`."""
    try:
        asyncio.run(main(argv))
    except MissingApiKeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


__all__ = [
    "AIGW_URL",
    "DEFAULT_MODEL",
    "HERE",
    "MAX_HISTORY_TURNS",
    "PROFILES",
    "SYSTEM_PROMPT",
    "VOCABULARY",
    "answer",
    "answer_result",
    "build",
    "build_arg_parser",
    "build_policy",
    "cli_main",
    "env_files",
    "load_key",
    "main",
    "mcp_tools",
    "record_history_turn",
    "server_config",
    "server_transport",
]


if __name__ == "__main__":
    cli_main()
