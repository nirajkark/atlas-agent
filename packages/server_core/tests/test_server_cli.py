"""Tests for `tdaq_server_core.server_cli`: shared MCP server argument parser helper."""

from __future__ import annotations

from tdaq_server_core.server_cli import build_server_arg_parser


def test_build_server_arg_parser_defaults_and_overrides():
    parser = build_server_arg_parser("Test MCP server", default_port=8001)
    defaults = parser.parse_args([])
    assert defaults.transport == "stdio"
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8001
    assert defaults.profile == "full"

    custom = parser.parse_args(
        ["--transport", "http", "--host", "0.0.0.0", "--port", "9000", "--profile", "run_control"]
    )
    assert custom.transport == "http"
    assert custom.host == "0.0.0.0"
    assert custom.port == 9000
    assert custom.profile == "run_control"
