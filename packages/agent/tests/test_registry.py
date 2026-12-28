"""Tests for `tdaq_agent.registry`: `stdio` and `http` MCP server configs & transports."""

from __future__ import annotations

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

from tdaq_agent.registry import McpServerConfig, build_transport


def test_stdio_config_builds_stdio_transport_compatible_with_fastmcp_client():
    cfg = McpServerConfig(
        name="is_live",
        transport="stdio",
        command="python3",
        args=["-m", "tdaq_is_live.server", "--transport", "stdio"],
        env={"WEBIS_URL": "http://127.0.0.1:8080"},
        cwd="/tmp",
    )
    tr = build_transport(cfg)
    assert isinstance(tr, StdioTransport)
    assert tr.command == "python3"
    assert tr.args == ["-m", "tdaq_is_live.server", "--transport", "stdio"]
    assert tr.env == {"WEBIS_URL": "http://127.0.0.1:8080"}
    assert tr.cwd == "/tmp"
    assert isinstance(Client(tr), Client)


def test_http_config_builds_streamable_http_transport_compatible_with_fastmcp_client():
    cfg = McpServerConfig(
        name="is_archive",
        transport="http",
        url="https://tdaq-mcp.cern.ch:8443/mcp",
        headers={"Authorization": "Bearer secret-token"},
    )
    tr = build_transport(cfg)
    assert isinstance(tr, StreamableHttpTransport)
    assert str(tr.url) == "https://tdaq-mcp.cern.ch:8443/mcp"
    assert tr.headers == {"Authorization": "Bearer secret-token"}
    assert isinstance(Client(tr), Client)


def test_registry_validation_rejects_invalid_configs_and_redacts_url_userinfo():
    with pytest.raises(ValueError, match="name"):
        McpServerConfig(name="   ", transport="stdio", command="python3")

    with pytest.raises(ValueError, match="command"):
        McpServerConfig(name="is_live", transport="stdio")

    with pytest.raises(ValueError, match="url"):
        McpServerConfig(
            name="is_live",
            transport="stdio",
            command="python3",
            url="http://127.0.0.1:8000/mcp",
        )

    with pytest.raises(ValueError, match="url"):
        McpServerConfig(name="is_archive", transport="http")

    with pytest.raises(ValueError, match="command"):
        McpServerConfig(
            name="is_archive",
            transport="http",
            url="http://127.0.0.1:8000/mcp",
            command="python3",
        )

    with pytest.raises(ValueError, match="scheme") as exc_info:
        McpServerConfig(
            name="bad",
            transport="http",
            url="ftp://alice:supersecret@example.com/mcp",
        )
    assert "supersecret" not in str(exc_info.value)

    with pytest.raises(ValueError, match="hostname"):
        McpServerConfig(name="bad", transport="http", url="https:///mcp")

    with pytest.raises(ValueError, match="whitespace"):
        McpServerConfig(name="bad", transport="http", url="http://127.0.0.1:8000/m cp")

    with pytest.raises(ValueError, match="Unsupported MCP transport"):
        McpServerConfig(name="bad", transport="grpc")  # type: ignore[arg-type]
