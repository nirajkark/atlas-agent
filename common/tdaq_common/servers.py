"""Server side, shared by both MCP servers: one way to register read-only tools.

Every tool registered with `read_only_tool`
- is annotated read-only (the clients behind it only send GET requests);
- turns the server's own error type into available=false with the reason, never a state;
- has long free text cut (LHC messages, *Full XML), so one reply cannot flood the model;
- is logged, one JSON line per call, if TDAQ_SERVER_LOG names a file.
"""

import functools
import json
import os
import time

READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}
MAX_TEXT = 600          # characters per string value
MAX_ITEMS = 200         # items per list


def cut(v, max_text: int = MAX_TEXT, max_items: int = MAX_ITEMS):
    """Shorten long strings and lists anywhere in a result, saying what was cut."""
    if isinstance(v, str) and len(v) > max_text:
        return v[:max_text] + f"... [cut, {len(v)} characters]"
    if isinstance(v, list):
        out = [cut(x, max_text, max_items) for x in v[:max_items]]
        return out + [f"... [cut, {len(v)} items]"] if len(v) > max_items else out
    if isinstance(v, dict):
        return {k: cut(x, max_text, max_items) for k, x in v.items()}
    return v


def _log(name: str, kwargs: dict, result, seconds: float) -> None:
    path = os.environ.get("TDAQ_SERVER_LOG")
    if not path:
        return
    line = {"time": time.time(), "tool": name, "args": kwargs, "seconds": round(seconds, 3),
            "available": result.get("available") if isinstance(result, dict) else None,
            "reason": result.get("reason") if isinstance(result, dict) else None,
            "chars": len(json.dumps(result, default=str))}
    with open(path, "a") as f:
        f.write(json.dumps(line, default=str) + "\n")


def read_only_tool(mcp, error_type: type[Exception], as_dict):
    """Decorator factory: `@tool` registers fn on `mcp`; `as_dict(err)` turns an error into a
    result."""
    def tool(fn):
        @functools.wraps(fn)
        def safe(*args, **kwargs):
            t0 = time.monotonic()
            try:
                r = fn(*args, **kwargs)
            except error_type as e:
                r = as_dict(e)
            r = cut(r)
            _log(fn.__name__, kwargs, r, time.monotonic() - t0)
            return r
        mcp.tool(annotations=READ_ONLY)(safe)
        return safe
    return tool
