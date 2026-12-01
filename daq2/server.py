"""DAQ-2: read-only MCP server for archived ATLAS TDAQ data in P-BEAST.

Run (stdio):  uv run python server.py
Environment:  PBEAST_URL, PBEAST_CA_BUNDLE
"""

import functools
import logging
from datetime import timedelta

from fastmcp import FastMCP

import catalog
import pbeast
import series
import timeutil
from errors import PBeastError

mcp = FastMCP("atlas-pbeast", instructions=(
    "Read-only access to ARCHIVED ATLAS TDAQ data (P-BEAST). Answer only from tool results. "
    "Every time needs a time zone; always state the zone in your answer. If available=false "
    "or a value is unknown, say so and why; missing data never means 'not running'."))

READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}


def tool(fn):
    """Register a read-only tool; failures become available=false with the reason."""
    @functools.wraps(fn)
    def safe(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PBeastError as e:
            return e.as_dict()
    mcp.tool(annotations=READ_ONLY)(safe)
    return safe


@tool
def pbeast_health(list_servers: bool = False) -> dict:
    """Is the P-BEAST archive service reachable and healthy?"""
    h = pbeast.health()
    r = {"available": True, "healthy": h.get("healthy")}
    if list_servers:
        r["servers"] = [s.get("name") for s in h.get("servers", [])]
    return r


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
