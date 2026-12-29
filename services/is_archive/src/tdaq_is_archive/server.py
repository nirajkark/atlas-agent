"""Thin FastMCP entrypoint for the archived ATLAS IS (P-BEAST) MCP server.

Strictly read-only, zero LLM or terminal dependencies, supporting `--transport stdio|http`
and `--profile full|run_control`.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from fastmcp import FastMCP

from tdaq_server_core import tooling
from tdaq_server_core.server_cli import DEFAULT_PROFILES, build_server_arg_parser

from .errors import PBeastError
from .tools import discovery, history, metrics, run_control

PROFILES: tuple[str, ...] = DEFAULT_PROFILES


def create_server(profile: str = "full") -> FastMCP:
    """Create a configured `FastMCP` server for the given tool profile (`full` or `run_control`)."""
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile {profile!r}; expected one of {PROFILES}")

    mcp = FastMCP("ATLAS TDAQ Archived IS (P-BEAST)")
    tool = tooling.read_only_tool(mcp, PBeastError, lambda e: e.as_dict())

    discovery.register(tool)
    run_control.register(tool)
    history.register(tool)
    if profile == "full":
        metrics.register(tool)

    return mcp


def build_arg_parser() -> argparse.ArgumentParser:
    return build_server_arg_parser(
        "Read-only MCP server for archived ATLAS TDAQ IS data (P-BEAST).",
        default_port=8002,
        profiles=PROFILES,
        profile_help="Tool profile to expose: 'full' (all 18 tools) or 'run_control' (default: full)",
    )


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for `tdaq-is-archive-server` and `python -m tdaq_is_archive.server`."""
    args = build_arg_parser().parse_args(argv)
    mcp = create_server(profile=args.profile)
    if args.transport == "http":
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
