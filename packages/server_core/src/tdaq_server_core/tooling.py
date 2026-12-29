"""Reusable read-only MCP tool wrapper shared by all TDAQ MCP servers.

Every tool registered with `read_only_tool`:
- validates its `EffectClass` at registration time (`READ` or `READ_HEAVY` only);
- registers with MCP `READ_ONLY_ANNOTATIONS` (`readOnlyHint=True`, `destructiveHint=False`,
  `idempotentHint=True`, `openWorldHint=True`) and `meta={"tdaq_effect": <effect>}`;
- converts the service's own error type into `available=false` with a machine-readable reason;
- applies Stage 3A deterministic credential redaction and Unicode scrubbing (`sanitize_payload`)
  before truncation, byte capping, envelope validation, and logging;
- caps oversized strings, lists, dicts, and total reply bytes (64 KB cap) so one call cannot
  flood the LLM;
- validates dicts containing `"available"` against `tdaq_contracts.check_envelope`;
- attaches backend HTTP queries recorded during the call (`_debug_queries`, with URL userinfo
  redacted) so CLI `-v` mode can display the exact Webis or P-BEAST query without polluting the
  LLM prompt;
- optionally appends one JSON line per call (with sanitized args) when `TDAQ_SERVER_LOG` points
  to a file.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from tdaq_contracts import (
    READ_ONLY_ANNOTATIONS,
    EffectClass,
    check_envelope,
    redact_url_userinfo,
    validate_read_only_effect,
)

from .execution import (
    _pop_queries as _pop_queries,
)
from .execution import (
    _reset_queries as _reset_queries,
)
from .execution import (
    bind_query_buffer as bind_query_buffer,
)
from .execution import (
    parallel_map as parallel_map,
)
from .execution import (
    query_buffer as query_buffer,
)
from .execution import (
    record_query as record_query,
)
from .sanitization import sanitize_payload

MAX_TEXT = 600          # characters per string value
MAX_ITEMS = 200         # items per list
MAX_KEYS = 100          # keys per dict
MAX_BYTES = 65536       # total serialized JSON byte cap per tool reply

_LOG_LOCK = threading.Lock()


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
        out_dict = {k: cut(x, max_text, max_items, max_keys) for k, x in items[:max_keys]}
        if len(items) > max_keys:
            out_dict["_truncated_keys"] = len(items) - max_keys
        return out_dict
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
    available = v.get("available", True)
    reason = v.get("reason")
    if not available and (not isinstance(reason, str) or not reason.strip()):
        reason = "truncated"
    return {
        "available": available,
        "reason": reason,
        "source": v.get("source"),
        "_truncated_bytes": len(raw.encode("utf-8")),
        "note": f"reply exceeded {max_bytes} bytes and was truncated; narrow your query.",
    }


def _sanitize_queries(queries: list[dict[str, str]]) -> list[dict[str, str]]:
    sanitized: list[dict[str, str]] = []
    for q in queries:
        entry = dict(q)
        if isinstance(entry.get("url"), str):
            entry["url"] = redact_url_userinfo(entry["url"])
        sanitized.append(sanitize_payload(entry))
    return sanitized


def _log(name: str, args: tuple, kwargs: dict, result, seconds: float) -> None:
    path = os.environ.get("TDAQ_SERVER_LOG")
    if not path:
        return
    raw_args = {"_pos": list(args), **kwargs} if args else dict(kwargs)
    logged_args = sanitize_payload(raw_args)
    line = {
        "time": time.time(),
        "tool": name,
        "args": logged_args,
        "seconds": round(seconds, 3),
        "available": result.get("available") if isinstance(result, dict) else None,
        "reason": sanitize_payload(result.get("reason")) if isinstance(result, dict) else None,
        "chars": len(json.dumps(result, default=str)),
    }
    try:
        with _LOG_LOCK, open(path, "a") as f:
            f.write(json.dumps(line, default=str) + "\n")
    except OSError:
        pass


def _finish(name: str, args: tuple, kwargs: dict, r, t0: float, queries: list[dict[str, str]]):
    r = sanitize_payload(r)
    r = _enforce_byte_cap(cut(r))
    if isinstance(r, dict) and "available" in r:
        check_envelope(r)
    _log(name, args, kwargs, r, time.monotonic() - t0)
    if isinstance(r, dict) and queries:
        r = {**r, "_debug_queries": _sanitize_queries(queries)}
    return r


def read_only_tool(
    mcp,
    error_type: type[Exception],
    as_dict: Callable[[Any], dict[str, Any]],
    *,
    default_effect: EffectClass = EffectClass.READ,
):
    """Decorator factory: `@tool` or `@tool(effect=EffectClass.READ_HEAVY)` registers `fn` on `mcp`.

    Enforces `validate_read_only_effect` eagerly at registration time and attaches
    `READ_ONLY_ANNOTATIONS` to every registered MCP tool.
    """
    validate_read_only_effect(default_effect)

    def _register(fn, effect: EffectClass):
        validated = validate_read_only_effect(effect)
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

            safe_async._tdaq_effect = validated  # type: ignore[attr-defined]
            mcp.tool(
                annotations=READ_ONLY_ANNOTATIONS,
                meta={"tdaq_effect": validated.value},
            )(safe_async)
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

        safe._tdaq_effect = validated  # type: ignore[attr-defined]
        mcp.tool(
            annotations=READ_ONLY_ANNOTATIONS,
            meta={"tdaq_effect": validated.value},
        )(safe)
        return safe

    def tool(fn=None, *, effect: EffectClass | None = None):
        chosen = default_effect if effect is None else effect
        validate_read_only_effect(chosen)
        if fn is not None:
            return _register(fn, chosen)
        return lambda f: _register(f, chosen)

    return tool
