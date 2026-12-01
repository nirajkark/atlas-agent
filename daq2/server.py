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


def _filtered(names: list[str], contains: str, limit: int = 100) -> dict:
    hit = [n for n in names if contains.lower() in n.lower()]
    return {"available": True, "total": len(hit), "names": hit[:limit],
            "truncated": len(hit) > limit or len(names) >= pbeast.MAX_NAMES}


@tool
def list_partitions(name_contains: str = "") -> dict:
    """Partitions that have archived data. Being listed does not mean it was running."""
    return _filtered(pbeast.partitions(), name_contains)


@tool
def list_classes(partition: str, name_contains: str = "") -> dict:
    """IS classes (types) archived for a partition, e.g. RCStateInfo."""
    return _filtered(pbeast.classes(partition), name_contains)


@tool
def list_attributes(partition: str, is_class: str, name_contains: str = "") -> dict:
    """Attributes archived for an IS class."""
    return _filtered(pbeast.attributes(partition, is_class), name_contains)


def _window(start: str, end: str, tz: str | None):
    a, b = timeutil.parse(start, tz), timeutil.parse(end, tz)
    timeutil.check_window(a, b)
    return a, min(b, timeutil.now())


@tool
def list_objects(partition: str, is_class: str, attribute: str, start: str, end: str,
                 timezone: str = "", name_contains: str = "") -> dict:
    """Objects whose attribute was archived between two times (at most 2 hours apart)."""
    a, b = _window(start, end, timezone)
    names = pbeast.objects(partition, is_class, attribute, timeutil.to_seconds(a),
                           timeutil.to_seconds(b))
    return {**_filtered(names, name_contains), "from": timeutil.describe(a),
            "to": timeutil.describe(b)}


def _load(partition: str, cls: str, attr: str, obj: str, a, b):
    """(segments, provenance) for one series in a window."""
    sid = pbeast.series_id(partition, cls, attr, obj)
    pts = series.points(pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b)))
    return series.segments(pts), {
        "series": sid, "points": len(pts), "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        "queried_from": timeutil.describe(a), "queried_to": timeutil.describe(b),
        **({"warning": "the server may have downsampled this series; exact change times are "
                       "approximate"} if series.maybe_downsampled(pts) else {})}


if __name__ == "__main__":
    logging.getLogger("fastmcp").setLevel(logging.WARNING)
    mcp.run(show_banner=False)
