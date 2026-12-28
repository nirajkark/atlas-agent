"""Pure MCP server core: tool wrapper, execution, validation, normalization, formatting, topology, and config.

Strictly free of guardrails, agent runtime, LLM SDKs, `fastmcp`, and `readline`.
"""

from . import (
    config,
    execution,
    formatting,
    normalization,
    server_cli,
    tooling,
    topology,
    validation,
)

__all__ = [
    "config",
    "execution",
    "formatting",
    "normalization",
    "server_cli",
    "tooling",
    "topology",
    "validation",
]
