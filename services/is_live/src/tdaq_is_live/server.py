"""Thin FastMCP entrypoint for the live ATLAS Information Service (IS via Webis) server.

Strictly read-only, TDAQ-release agnostic (depends only on the Webis instance pointed to by
`WEBIS_URL`), zero LLM dependencies, and no PMG access.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from fastmcp import FastMCP

from tdaq_runtime.core.tooling import read_only_tool

from . import webis
from .tools import (
    _error_dict,
    register_counters,
    register_discovery,
    register_run_control,
)

PROFILES: tuple[str, ...] = ("full", "run_control")


def create_server(profile: str = "full") -> FastMCP:
    """Create a read-only FastMCP server configured with the requested tool profile.

    - `full` (default): all 10 tools (discovery + run_control + counters).
    - `run_control`: 9 tools (discovery + run_control, omitting DF counters).
    """
    if profile not in PROFILES:
        raise ValueError(f"Unknown server profile {profile!r}; expected one of {PROFILES}")

    mcp = FastMCP("ATLAS TDAQ Live IS (Webis)")
    tool = read_only_tool(mcp, webis.WebisError, _error_dict)
    register_discovery(tool)
    register_run_control(tool)
    if profile == "full":
        register_counters(tool)
    return mcp


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Read-only MCP server for live ATLAS Information Service (IS via Webis)."
    )
    ap.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="MCP transport to serve (default: stdio)",
    )
    ap.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host for --transport http (default: 127.0.0.1)",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=8001,
        help="Bind port for --transport http (default: 8001)",
    )
    ap.add_argument(
        "--profile",
        choices=PROFILES,
        default="full",
        help="Tool profile to expose (default: full)",
    )
    return ap


def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    mcp = create_server(profile=args.profile)
    if args.transport == "http":
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
