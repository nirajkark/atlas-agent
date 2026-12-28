"""MCP server transport registry supporting both local `stdio` and remote Streamable HTTP."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

from tdaq_contracts.urls import validate_http_url


@dataclass(frozen=True)
class McpServerConfig:
    """Declarative MCP server connection config for CLI subprocesses or FastAPI HTTP servers."""

    name: str
    transport: Literal["stdio", "http"]
    command: str | None = None
    args: Sequence[str] = ()
    env: dict[str, str] | None = None
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("McpServerConfig.name must be a non-empty string")
        if self.transport == "stdio":
            if not isinstance(self.command, str) or not self.command.strip():
                raise ValueError("stdio MCP server config requires a non-empty 'command'")
            if self.url is not None or self.headers is not None:
                raise ValueError("stdio MCP server config cannot set 'url' or 'headers'")
        elif self.transport == "http":
            if self.url is None:
                raise ValueError("http MCP server config requires 'url'")
            validate_http_url(self.url)
            if (
                self.command is not None
                or bool(self.args)
                or self.env is not None
                or self.cwd is not None
            ):
                raise ValueError(
                    "http MCP server config cannot set 'command', 'args', 'env', or 'cwd'"
                )
        else:
            raise ValueError(
                f"Unsupported MCP transport {self.transport!r} (expected 'stdio' or 'http')"
            )


def build_transport(cfg: McpServerConfig) -> StdioTransport | StreamableHttpTransport:
    """Build a `fastmcp.Client`-compatible transport from a validated `McpServerConfig`."""
    if cfg.transport == "stdio":
        if not cfg.command:
            raise ValueError("stdio MCP server config requires a non-empty 'command'")
        return StdioTransport(
            command=cfg.command,
            args=list(cfg.args),
            env=dict(cfg.env) if cfg.env is not None else None,
            cwd=cfg.cwd,
        )
    if cfg.transport == "http":
        if cfg.url is None:
            raise ValueError("http MCP server config requires 'url'")
        validated_url = validate_http_url(cfg.url)
        return StreamableHttpTransport(
            url=validated_url,
            headers=dict(cfg.headers) if cfg.headers is not None else None,
        )
    raise ValueError(
        f"Unsupported MCP transport {cfg.transport!r} (expected 'stdio' or 'http')"
    )


__all__ = [
    "McpServerConfig",
    "build_transport",
]
