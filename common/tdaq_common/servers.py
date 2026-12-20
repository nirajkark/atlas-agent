"""Reusable read-only MCP tool wrapper shared by all DAQ MCP servers (DAQ-WP2).

Every tool registered with `read_only_tool`:
- is annotated read-only (the underlying clients only send HTTP GET requests);
- converts the service's own error type into `available=false` with a machine-readable reason;
- caps oversized strings, lists, dicts, and total reply bytes so one call cannot flood the LLM;
- attaches backend HTTP queries recorded during the call (`_debug_queries`) so CLI `-v` mode
  can display the exact Webis or P-BEAST query without polluting the LLM prompt;
- optionally appends one JSON line per call when `TDAQ_SERVER_LOG` points to a file.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import functools
import inspect
import json
import os
import threading
import time

from . import provenance

READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}
MAX_TEXT = 600          # characters per string value
MAX_ITEMS = 200         # items per list
MAX_KEYS = 100          # keys per dict
MAX_BYTES = 65536       # total serialized JSON byte cap per tool reply

_LOG_LOCK = threading.Lock()
_QUERY_LOCK = threading.Lock()
_QUERY_TLS = threading.local()


def _reset_queries() -> None:
    _QUERY_TLS.items = []


def record_query(service: str, url: str) -> None:
    """Record a backend HTTP GET URL executed during the current tool call (for `-v` debug)."""
    buf = getattr(_QUERY_TLS, "items", None)
    if buf is not None:
        with _QUERY_LOCK:
            buf.append({"service": service, "url": url})


def query_buffer():
    """The query list of the current tool call, to hand to worker threads (None when not recording)."""
    return getattr(_QUERY_TLS, "items", None)


def bind_query_buffer(buf) -> None:
    """Make queries recorded in this worker thread go to `buf` (the calling tool's list)."""
    _QUERY_TLS.items = buf


def parallel_map(keys, fn, max_workers: int = 6) -> dict:
    """Apply `fn` to each key in parallel, preserving input order and `-v` query recording."""
    keys = list(keys)
    if len(keys) <= 1:
        return {k: fn(k) for k in keys}
    buf = query_buffer()

    def _run(k):
        bind_query_buffer(buf)
        try:
            return fn(k)
        finally:
            bind_query_buffer(None)

    with ThreadPoolExecutor(max_workers=min(max_workers, len(keys))) as pool:
        return dict(zip(keys, pool.map(_run, keys)))


def _pop_queries() -> list[dict]:
    buf = getattr(_QUERY_TLS, "items", None)
    _QUERY_TLS.items = None
    return list(buf) if buf else []


def cut(v, max_text: int = MAX_TEXT, max_items: int = MAX_ITEMS, max_keys: int = MAX_KEYS):
    """Shorten long strings, lists, and oversized dicts anywhere in a result."""
    if isinstance(v, str) and len(v) > max_text:
        return v[:max_text] + f"... [cut, {len(v)} characters]"
    if isinstance(v, list):
        out = [cut(x, max_text, max_items, max_keys) for x in v[:max_items]]
        if len(v) > max_items:
            sentinel = (
                {"_truncated": f"... [cut, {len(v)} items]"}
                if out and all(isinstance(x, dict) for x in out)
                else f"... [cut, {len(v)} items]"
            )
            return out + [sentinel]
        return out
    if isinstance(v, dict):
        items = list(v.items())
        out = {k: cut(x, max_text, max_items, max_keys) for k, x in items[:max_keys]}
        if len(items) > max_keys:
            out["_truncated_keys"] = len(items) - max_keys
        return out
    return v


def _enforce_byte_cap(v, max_bytes: int = MAX_BYTES):
    """Ensure a single tool reply cannot exceed `max_bytes` in the LLM context window."""
    if not isinstance(v, dict):
        return v
    raw = json.dumps(v, default=str)
    if len(raw.encode("utf-8")) <= max_bytes:
        return v
    shrunk = cut(v, max_text=200, max_items=40, max_keys=40)
    raw2 = json.dumps(shrunk, default=str)
    if len(raw2.encode("utf-8")) <= max_bytes:
        shrunk["_truncated_bytes"] = len(raw.encode("utf-8"))
        return shrunk
    return {
        "available": v.get("available", True),
        "reason": v.get("reason"),
        "source": v.get("source"),
        "_truncated_bytes": len(raw.encode("utf-8")),
        "note": f"reply exceeded {max_bytes} bytes and was truncated; narrow your query.",
    }


def _log(name: str, args: tuple, kwargs: dict, result, seconds: float) -> None:
    path = os.environ.get("TDAQ_SERVER_LOG")
    if not path:
        return
    logged_args = {"_pos": list(args), **kwargs} if args else kwargs
    line = {
        "time": time.time(),
        "tool": name,
        "args": logged_args,
        "seconds": round(seconds, 3),
        "available": result.get("available") if isinstance(result, dict) else None,
        "reason": result.get("reason") if isinstance(result, dict) else None,
        "chars": len(json.dumps(result, default=str)),
    }
    try:
        with _LOG_LOCK, open(path, "a") as f:
            f.write(json.dumps(line, default=str) + "\n")
    except OSError:
        pass


def _finish(name: str, args: tuple, kwargs: dict, r, t0: float, queries: list[dict]):
    r = _enforce_byte_cap(cut(r))
    if isinstance(r, dict) and "available" in r:
        provenance.check(r)
    _log(name, args, kwargs, r, time.monotonic() - t0)
    if isinstance(r, dict) and queries:
        r = {**r, "_debug_queries": queries}
    return r


def read_only_tool(mcp, error_type: type[Exception], as_dict):
    """Decorator factory: `@tool` registers `fn` on `mcp` with read-only annotations."""
    def tool(fn):
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def safe_async(*args, **kwargs):
                t0 = time.monotonic()
                _reset_queries()
                try:
                    r = await fn(*args, **kwargs)
                except error_type as e:
                    r = as_dict(e)
                finally:
                    queries = _pop_queries()
                return _finish(fn.__name__, args, kwargs, r, t0, queries)
            mcp.tool(annotations=READ_ONLY)(safe_async)
            return safe_async

        @functools.wraps(fn)
        def safe(*args, **kwargs):
            t0 = time.monotonic()
            _reset_queries()
            try:
                r = fn(*args, **kwargs)
            except error_type as e:
                r = as_dict(e)
            finally:
                queries = _pop_queries()
            return _finish(fn.__name__, args, kwargs, r, t0, queries)
        mcp.tool(annotations=READ_ONLY)(safe)
        return safe
    return tool
