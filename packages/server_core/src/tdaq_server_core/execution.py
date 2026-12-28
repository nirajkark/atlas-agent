"""Thread-local HTTP query recording and order-preserving parallel execution for MCP tools."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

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


def query_buffer() -> list[dict[str, str]] | None:
    """The query list of the current tool call, to hand to worker threads (None when not recording)."""
    return getattr(_QUERY_TLS, "items", None)


def bind_query_buffer(buf: list[dict[str, str]] | None) -> None:
    """Make queries recorded in this worker thread go to `buf` (the calling tool's list)."""
    _QUERY_TLS.items = buf


def parallel_map(keys, fn: Callable[[Any], Any], max_workers: int = 6) -> dict:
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
        return dict(zip(keys, pool.map(_run, keys), strict=True))


def _pop_queries() -> list[dict[str, str]]:
    buf = getattr(_QUERY_TLS, "items", None)
    _QUERY_TLS.items = None
    return list(buf) if buf else []


__all__ = [
    "bind_query_buffer",
    "parallel_map",
    "query_buffer",
    "record_query",
]
