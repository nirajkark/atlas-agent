"""MCP server transport registry supporting both local `stdio` and remote Streamable HTTP."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from fastmcp.client.transports import StdioTransport, StreamableHttpTransport

_BAD_URL_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")
_USERINFO_FALLBACK = re.compile(r"(^[a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@")


def _redact_url_userinfo(url: str) -> str:
    if not isinstance(url, str) or not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return _USERINFO_FALLBACK.sub(r"\1", url)
    if "@" not in parts.netloc:
        return url
    _, hostport = parts.netloc.rsplit("@", 1)
    return urlunsplit((parts.scheme, hostport, parts.path, parts.query, parts.fragment))


def _validate_http_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("HTTP MCP server URL must be a non-empty string")
    cleaned = url.strip()
    safe_display = _redact_url_userinfo(cleaned)
    if _BAD_URL_CHARS.search(cleaned):
        raise ValueError(f"URL contains whitespace or control characters: {safe_display!r}")
    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise ValueError(f"Malformed URL {safe_display!r}: {exc}") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError(
            f"Unsupported URL scheme {parts.scheme!r} in {safe_display!r} (expected http/https)"
        )
    if not parts.netloc or not parts.hostname:
        raise ValueError(f"URL is missing a hostname: {safe_display!r}")
    try:
        _ = parts.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in URL {safe_display!r}: {exc}") from exc
    return cleaned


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
            _validate_http_url(self.url)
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
        validated_url = _validate_http_url(cfg.url)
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
