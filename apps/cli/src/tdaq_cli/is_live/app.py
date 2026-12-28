"""Thin Process 2 CLI entrypoint for live ATLAS IS data via Webis.

Delegates all headless agent behavior (prompts, policy, MCP config, partition discovery,
agent factory) to `tdaq_agent.profiles.is_live`, owning only CLI flag parsing, terminal
REPL (`readline`), console verbose output, and exit-code handling.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from fastmcp import Client

from tdaq_agent.bridge import mcp_tools
from tdaq_agent.events import ConsoleEventSink, EventSink
from tdaq_agent.keys import MissingApiKeyError
from tdaq_agent.profiles.is_live import (
    DEFAULT_WEBIS_URL,
    PROFILES,
    answer,
    build,
    build_policy,
    known_partitions,
    prompt_with_partitions,
    server_transport,
)
from tdaq_agent.trace import Trace
from tdaq_cli.repl import DEFAULT_MODEL, history_enabled, run_repl
from tdaq_cli.repl import build_arg_parser as _build_base_arg_parser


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
    "build_arg_parser",
    "cli_main",
    "main",
]


if __name__ == "__main__":
    cli_main()
