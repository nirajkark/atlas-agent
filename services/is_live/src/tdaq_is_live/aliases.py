"""Pure case-insensitive shorthand aliases for verified live IS server and object names."""

from __future__ import annotations

SERVER_ALIASES: dict[str, str] = {
    "rc": "RunCtrl",
    "runcntrl": "RunCtrl",
    "runcontrol": "RunCtrl",
    "run_ctrl": "RunCtrl",
    "rp": "RunParams",
    "run_params": "RunParams",
}

# Keyed by lowercase canonical server name.
OBJECT_ALIASES: dict[str, dict[str, str]] = {
    "runparams": {
        "lb": "LumiBlock",
        "rp": "RunParams",
        "r4p": "Ready4Physics",
    },
}


def resolve_server_alias(name: str) -> str:
    """Expand a documented live IS server shorthand (case-insensitive), or return `name` trimmed."""
    if not isinstance(name, str):
        return name
    cleaned = name.strip()
    return SERVER_ALIASES.get(cleaned.lower(), cleaned)


def resolve_object_alias(server: str, name: str) -> str:
    """Expand a documented live IS object shorthand within `server` (case-insensitive)."""
    if not isinstance(name, str):
        return name
    cleaned = name.strip()
    canonical_server = resolve_server_alias(server).lower() if isinstance(server, str) else ""
    table = OBJECT_ALIASES.get(canonical_server)
    if not table:
        return cleaned
    return table.get(cleaned.lower(), cleaned)


__all__ = [
    "OBJECT_ALIASES",
    "SERVER_ALIASES",
    "resolve_object_alias",
    "resolve_server_alias",
]
