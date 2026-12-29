"""Thin Process 2 CLI entrypoint for archived ATLAS TDAQ IS data via P-BEAST.

Delegates all headless agent behavior (prompts, policy, MCP config, agent factory) to
`tdaq_agent.profiles.is_archive`, owning only CLI flag parsing, terminal REPL (`readline`),
console verbose output, and exit-code handling.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from fastmcp import Client

from tdaq_agent.bridge import mcp_tools
from tdaq_agent.events import ConsoleEventSink, EventSink
from tdaq_agent.factory import build_guardrail_pipeline, default_guardrail_config
from tdaq_agent.keys import MissingApiKeyError
from tdaq_agent.profiles.is_archive import (
    AIGW_URL,
    MAX_HISTORY_TURNS,
    PROFILES,
    SYSTEM_PROMPT,
    answer,
    build,
    build_policy,
    build_policy_spec,
    load_key,
    server_transport,
)
from tdaq_agent.trace import Trace
from tdaq_cli import repl
from tdaq_guardrails.types import GuardrailMode

DEFAULT_MODEL = repl.DEFAULT_MODEL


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
    policy_spec = build_policy_spec()
    policy = build_policy()
    api_key = load_key()
    guardrail_cfg = default_guardrail_config().model_copy(
        update={
            "mode": GuardrailMode(args.guardrails),
            "judge_model": args.judge_model,
        }
    )
    pipeline = build_guardrail_pipeline(
        policy_spec,
        guardrail_cfg,
        api_key=api_key,
        base_url=AIGW_URL,
        system_prompt=SYSTEM_PROMPT,
    )

    transport = server_transport(profile=args.profile, mcp_url=args.mcp_url)
    async with Client(transport) as client:
        tools = await mcp_tools(
            client,
            args.verbose,
            trace.record,
            on_event=sink,
            guardrails=pipeline,
        )
        agent = build(
            args.model,
            tools,
            verbose=args.verbose,
            seed=args.seed,
            api_key=api_key,
            on_event=sink,
        )

        if args.question:
            print(
                await answer(
                    agent,
                    args.question,
                    trace=trace,
                    policy=policy,
                    on_event=sink,
                    guardrails=pipeline,
                )
            )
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
            guardrails=pipeline,
        )


def cli_main(argv: Sequence[str] | None = None) -> None:
    """Synchronous console_scripts entrypoint for `tdaq-is-archive`."""
    try:
        asyncio.run(main(argv))
    except MissingApiKeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


__all__ = [
    "DEFAULT_MODEL",
    "build_arg_parser",
    "cli_main",
    "main",
]


if __name__ == "__main__":
    cli_main()
