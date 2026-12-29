"""Thin FastMCP entrypoint for the live ATLAS Information Service (IS via Webis) server.

Strictly read-only, TDAQ-release agnostic (depends only on the Webis instance pointed to by
`WEBIS_URL`), zero LLM dependencies, and no PMG access.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from fastmcp import FastMCP

from tdaq_server_core.server_cli import DEFAULT_PROFILES, build_server_arg_parser
from tdaq_server_core.tooling import read_only_tool

from . import webis
from .helpers import _error_dict
from .tools import (
    register_counters,
    register_discovery,
    register_run_control,
    register_run_params,
)

PROFILES: tuple[str, ...] = DEFAULT_PROFILES


def create_server(profile: str = "full") -> FastMCP:
    """Create a read-only FastMCP server configured with the requested tool profile.

    - `full` (default): all 10 tools (discovery + run_control + run_params + counters).
    - `run_control`: 9 tools (discovery + run_control + run_params, omitting DF counters).
    """
    if profile not in PROFILES:
        raise ValueError(f"Unknown server profile {profile!r}; expected one of {PROFILES}")

    mcp = FastMCP("ATLAS TDAQ Live IS (Webis)")
    tool = read_only_tool(mcp, webis.WebisError, _error_dict)
    register_discovery(tool)
    register_run_control(tool)
    register_run_params(tool)
    if profile == "full":
        register_counters(tool)
    return mcp


def build_arg_parser() -> argparse.ArgumentParser:
    return build_server_arg_parser(
        "Read-only MCP server for live ATLAS Information Service (IS via Webis).",
        default_port=8001,
        profiles=PROFILES,
    )


def main(argv: Sequence[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    mcp = create_server(profile=args.profile)
    if args.transport == "http":
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
