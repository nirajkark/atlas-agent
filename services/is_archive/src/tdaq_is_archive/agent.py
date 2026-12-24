"""CLI agent for archived ATLAS TDAQ IS data via P-BEAST (`tdaq-is-archive`).

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP/stdio--> tdaq_is_archive.server --HTTP GET--> P-BEAST
"""

from __future__ import annotations

import argparse
import asyncio
import os
import pathlib
import sys
from collections.abc import Sequence

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from tdaq_runtime.agent import bridge, cli, keys, loop
from tdaq_runtime.agent.trace import Trace
from tdaq_runtime.guardrails.input_gates import missing_timezone_gate

from .prompt import SYSTEM_PROMPT, VOCABULARY
from .server import PROFILES

HERE = pathlib.Path(__file__).resolve().parent
SERVICE_DIR = HERE.parent.parent
AIGW_URL = "https://aigw.cern.ch/"
DEFAULT_MODEL = cli.DEFAULT_MODEL
MAX_HISTORY_TURNS = cli.MAX_HISTORY_TURNS

POLICY = loop.Policy(
    source="P-BEAST",
    no_tool_hint=(
        "Every fact about archived data must come from a tool. Call the right tool with valid "
        "arguments, or, if the partition or time zone is missing, ask the user."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    grounding=os.environ.get("TDAQ_GROUNDING", "mark"),
    pre_check=missing_timezone_gate,
    ground_with_prior=True,
)

TRACE = Trace(model="")
mcp_tools = bridge.mcp_tools


def server_transport(profile: str = "full") -> StdioTransport:
    """Start `python -m tdaq_is_archive.server --transport stdio` with allowlisted env vars."""
    env = {
        k: os.environ[k]
        for k in ("PBEAST_URL", "PBEAST_CA_BUNDLE", "TDAQ_SERVER_LOG")
        if k in os.environ
    }
    args = ["-m", "tdaq_is_archive.server", "--transport", "stdio"]
    if profile != "full":
        args.extend(["--profile", profile])
    return StdioTransport(command=sys.executable, args=args, env=env)


def load_key() -> str:
    """Load `AIGW_API_KEY` from env, repo root `.env`, or `services/is_archive/.env`."""
    return keys.load_key(*keys.default_env_files(SERVICE_DIR))


def build(model: str, tools, *, verbose: bool = False, seed: int | None = 0):
    TRACE.model = model
    kwargs: dict = {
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
        kwargs["callbacks"] = [loop.VerboseLLMCallback(model)]
    llm = ChatOpenAI(**kwargs)
    return create_agent(llm, tools, system_prompt=SYSTEM_PROMPT).with_config(
        recursion_limit=loop.recursion_limit()
    )


async def answer_result(
    agent,
    question: str,
    trace: Trace | None = None,
    history: list[dict[str, str]] | None = None,
    *,
    prior_tool_results: Sequence[object] | None = None,
) -> loop.Result:
    trace = trace or TRACE
    trace.start()
    res = await loop.run(
        agent,
        question,
        POLICY,
        history=history,
        prior_tool_results=prior_tool_results,
    )
    trace.write(question, res)
    return res


async def answer(
    agent,
    question: str,
    trace: Trace | None = None,
    history: list[dict[str, str]] | None = None,
    *,
    prior_tool_results: Sequence[object] | None = None,
) -> str:
    return (
        await answer_result(
            agent,
            question,
            trace=trace,
            history=history,
            prior_tool_results=prior_tool_results,
        )
    ).text


def record_history_turn(history: list[dict[str, str]], question: str, reply: str) -> bool:
    """Append `(question, reply)` to `history` without live-snapshot stamping."""
    return cli.record_history_turn(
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
    return cli.build_arg_parser(
        "Archived ATLAS IS (P-BEAST) agent.",
        default_model=DEFAULT_MODEL,
        extra_args=_add_service_args,
    )


async def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    use_history = cli.history_enabled(args)

    async with Client(server_transport(profile=args.profile)) as client:
        tools = await mcp_tools(client, args.verbose, TRACE.record)
        agent = build(args.model, tools, verbose=args.verbose, seed=args.seed)

        if args.question:
            print(await answer(agent, args.question))
            return

        await cli.run_repl(
            agent,
            POLICY,
            service_name="is_archive",
            model=args.model,
            use_history=use_history,
            stamp_live=False,
            trace=TRACE,
            max_history_turns=MAX_HISTORY_TURNS,
        )


def cli_main() -> None:
    """Synchronous console_scripts entrypoint for `tdaq-is-archive`."""
    asyncio.run(main())


__all__ = [
    "AIGW_URL",
    "DEFAULT_MODEL",
    "MAX_HISTORY_TURNS",
    "POLICY",
    "SYSTEM_PROMPT",
    "TRACE",
    "VOCABULARY",
    "answer",
    "answer_result",
    "build",
    "build_arg_parser",
    "cli_main",
    "load_key",
    "main",
    "mcp_tools",
    "record_history_turn",
    "server_transport",
]


if __name__ == "__main__":
    cli_main()
