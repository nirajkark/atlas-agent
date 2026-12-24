"""Thin CLI agent entrypoint for live ATLAS IS data via Webis.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP/stdio--> tdaq_is_live.server --HTTP GET--> Webis --> IS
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
from fastmcp.client.transports import StdioTransport
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from tdaq_runtime.agent.bridge import mcp_tools
from tdaq_runtime.agent.cli import (
    DEFAULT_MODEL,
    history_enabled,
    run_repl,
)
from tdaq_runtime.agent.cli import build_arg_parser as _build_base_arg_parser
from tdaq_runtime.agent.keys import default_env_files
from tdaq_runtime.agent.keys import load_key as _load_key
from tdaq_runtime.agent.loop import Policy, Result, VerboseLLMCallback, recursion_limit, run
from tdaq_runtime.agent.trace import Trace

from . import config
from .prompt import SYSTEM_PROMPT, VOCABULARY, prompt_with_partitions
from .server import PROFILES

HERE = pathlib.Path(__file__).resolve().parent
AIGW_URL = "https://aigw.cern.ch/"

POLICY = Policy(
    source="IS",
    no_tool_hint=(
        "Every fact about IS must come from a tool. Call the right tool with valid arguments, "
        "or, if the partition or server is missing, ask the user."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    grounding=os.environ.get("TDAQ_GROUNDING", "mark"),
)

TRACE = Trace(model="")


def server_transport(
    webis_url: str | None = None,
    *,
    profile: str = "full",
) -> StdioTransport:
    """Start `tdaq_is_live.server` over MCP stdio with an explicit allowlisted environment."""
    resolved_url = (
        config.validate_http_url(webis_url).rstrip("/")
        if webis_url
        else config.webis_url()
    )
    env = {"WEBIS_URL": resolved_url}
    for key in ("WEBIS_TZ", "WEBIS_TIMEOUT", "TDAQ_SERVER_LOG"):
        if key in os.environ:
            env[key] = os.environ[key]
    args = ["-m", "tdaq_is_live.server", "--transport", "stdio"]
    if profile != "full":
        args.extend(["--profile", profile])
    return StdioTransport(command=sys.executable, args=args, env=env)


def load_key() -> str:
    """Load `AIGW_API_KEY` from env, repo root `.env`, or `services/is_live/.env` only."""
    return _load_key(*default_env_files(HERE.parent.parent))


async def known_partitions(client) -> list[str]:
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
    tools,
    *,
    verbose: bool = False,
    seed: int | None = 0,
    system_prompt: str = SYSTEM_PROMPT,
):
    TRACE.model = model
    kwargs: dict[str, Any] = {
        "model": model,
        "base_url": AIGW_URL,
        "api_key": load_key(),
        "temperature": 0,
        "timeout": 120,
        "max_retries": 1,
    }
    if seed is not None:
        kwargs["seed"] = seed
    if verbose:
        kwargs["callbacks"] = [VerboseLLMCallback(model)]
    llm = ChatOpenAI(**kwargs)
    return create_agent(llm, tools, system_prompt=system_prompt).with_config(
        recursion_limit=recursion_limit()
    )


async def answer_result(
    agent,
    question: str,
    trace: Trace | None = None,
    history: list[dict] | None = None,
) -> Result:
    trace = trace or TRACE
    trace.start()
    res = await run(agent, question, POLICY, history=history)
    trace.write(question, res)
    return res


async def answer(
    agent,
    question: str,
    trace: Trace | None = None,
    history: list[dict] | None = None,
) -> str:
    return (await answer_result(agent, question, trace=trace, history=history)).text


def _add_live_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument(
        "-w",
        "--webis",
        help=f"Webis URL (default: $WEBIS_URL or {config.DEFAULT_WEBIS_URL})",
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

    async with Client(server_transport(args.webis, profile=args.profile)) as client:
        tools = await mcp_tools(client, args.verbose, TRACE.record)
        partitions = await known_partitions(client)
        if args.verbose:
            print(f"   [setup] partitions given to the model: {', '.join(partitions) or 'none'}")
        agent = build(
            args.model,
            tools,
            verbose=args.verbose,
            seed=args.seed,
            system_prompt=prompt_with_partitions(partitions),
        )

        if args.question:
            print(await answer(agent, args.question))
            return

        await run_repl(
            agent,
            POLICY,
            service_name="is_live",
            model=args.model,
            use_history=use_history,
            stamp_live=True,
            trace=TRACE,
        )


def cli_main() -> None:
    asyncio.run(main())


__all__ = [
    "AIGW_URL",
    "HERE",
    "POLICY",
    "SYSTEM_PROMPT",
    "TRACE",
    "VOCABULARY",
    "answer",
    "answer_result",
    "build",
    "build_arg_parser",
    "cli_main",
    "known_partitions",
    "load_key",
    "main",
    "prompt_with_partitions",
    "server_transport",
]


if __name__ == "__main__":
    cli_main()
