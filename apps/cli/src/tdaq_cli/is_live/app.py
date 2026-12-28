"""Process 2 CLI agent entrypoint for live ATLAS IS data via Webis.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP (stdio or HTTP)--> tdaq_is_live.server --HTTP--> Webis

Strictly isolated from Process 1: never imports `tdaq_is_live`, `tdaq_is_archive`, or
`tdaq_server_core`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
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
from tdaq_agent.trace import Trace
from tdaq_cli.repl import DEFAULT_MODEL, history_enabled, run_repl
from tdaq_cli.repl import build_arg_parser as _build_base_arg_parser

from .prompt import SYSTEM_PROMPT, VOCABULARY, prompt_with_partitions

HERE = pathlib.Path(__file__).resolve().parent
AIGW_URL = DEFAULT_BASE_URL
DEFAULT_WEBIS_URL = "http://127.0.0.1:8080"
PROFILES = ("full", "run_control")


def _resolve_webis_url(webis_url: str | None) -> str:
    raw = (webis_url or os.environ.get("WEBIS_URL") or DEFAULT_WEBIS_URL).strip()
    # Reuse `McpServerConfig`'s strict HTTP URL validation without importing `tdaq_server_core`.
    McpServerConfig(name="_webis", transport="http", url=raw)
    return raw.rstrip("/")


def build_policy(*, grounding: str | None = None) -> Policy:
    """Build a fresh per-session `Policy` for live IS with lazy grounding mode resolution."""
    return Policy(
        source="IS",
        no_tool_hint=(
            "Every fact about IS must come from a tool. Call the right tool with valid arguments, "
            "or, if the partition or server is missing, ask the user."
        ),
        malformed_hint="Use exact tool names and valid JSON arguments.",
        grounding=grounding if grounding is not None else default_grounding_mode(),
    )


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
) -> Result:
    """Run one guarded live-IS turn with optional trace and event sink."""
    return await run_turn(
        agent,
        question,
        policy if policy is not None else build_policy(),
        trace=trace,
        history=history,
        on_event=on_event,
    )


async def answer(
    agent: Any,
    question: str,
    trace: Trace | None = None,
    history: Sequence[dict[str, Any]] | None = None,
    *,
    policy: Policy | None = None,
    on_event: EventSink | None = None,
) -> str:
    return (
        await answer_result(
            agent,
            question,
            trace=trace,
            history=history,
            policy=policy,
            on_event=on_event,
        )
    ).text


def _add_live_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument(
        "-w",
        "--webis",
        help=f"Webis URL (default: $WEBIS_URL or {DEFAULT_WEBIS_URL})",
    )
    ap.add_argument(
        "--profile",
        choices=PROFILES,
        default="full",
        help="MCP server tool profile (default: full)",
    )


def build_arg_parser() -> argparse.ArgumentParser:
    return _build_base_arg_parser(
        "Live ATLAS Information Service (IS via Webis) agent.",
        default_model=DEFAULT_MODEL,
        extra_args=_add_live_args,
    )


async def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    use_history = history_enabled(args)
    sink: EventSink | None = ConsoleEventSink() if args.verbose else None
    trace = Trace(model=args.model)
    policy = build_policy()

    transport = server_transport(args.webis, profile=args.profile, mcp_url=args.mcp_url)
    async with Client(transport) as client:
        tools = await mcp_tools(client, args.verbose, trace.record, on_event=sink)
        partitions = await known_partitions(client)
        if args.verbose:
            print(f"   [setup] partitions given to the model: {', '.join(partitions) or 'none'}")
        agent = build(
            args.model,
            tools,
            verbose=args.verbose,
            seed=args.seed,
            system_prompt=prompt_with_partitions(partitions),
            on_event=sink,
        )

        if args.question:
            print(await answer(agent, args.question, trace=trace, policy=policy, on_event=sink))
            return

        await run_repl(
            agent,
            policy,
            service_name="is_live",
            model=args.model,
            use_history=use_history,
            stamp_live=True,
            trace=trace,
            on_event=sink,
        )


def cli_main(argv: Sequence[str] | None = None) -> None:
    """Synchronous console_scripts entrypoint for `tdaq-is-live`."""
    try:
        asyncio.run(main(argv))
    except MissingApiKeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


__all__ = [
    "AIGW_URL",
    "DEFAULT_WEBIS_URL",
    "HERE",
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
    "known_partitions",
    "load_key",
    "main",
    "mcp_tools",
    "prompt_with_partitions",
    "server_config",
    "server_transport",
]


if __name__ == "__main__":
    cli_main()
