"""Shared CLI argument parser helper for read-only TDAQ MCP servers."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PROFILES: tuple[str, ...] = ("full", "run_control")


def build_server_arg_parser(
    description: str,
    *,
    default_port: int,
    default_host: str = DEFAULT_HOST,
    profiles: Sequence[str] = DEFAULT_PROFILES,
    default_profile: str = "full",
    profile_help: str | None = None,
) -> argparse.ArgumentParser:
    """Build the standard `--transport`/`--host`/`--port`/`--profile` MCP server parser."""
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="MCP transport to serve (default: stdio)",
    )
    ap.add_argument(
        "--host",
        default=default_host,
        help=f"Bind host for --transport http (default: {default_host})",
    )
    ap.add_argument(
        "--port",
        type=int,
        default=default_port,
        help=f"Bind port for --transport http (default: {default_port})",
    )
    ap.add_argument(
        "--profile",
        choices=tuple(profiles),
        default=default_profile,
        help=profile_help or f"Tool profile to expose (default: {default_profile})",
    )
    return ap


__all__ = ["DEFAULT_HOST", "DEFAULT_PROFILES", "build_server_arg_parser"]
