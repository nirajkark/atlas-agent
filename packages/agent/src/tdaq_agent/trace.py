"""Traces: one JSON line per question, with every tool call, the checks that fired, and the
answer, so a run can be inspected and compared later. Set `TDAQ_TRACE` to a file to enable.

Uses `contextvars` so concurrent async requests never cross-contaminate tool call lists, and
serializes JSONL appends with a module-level thread lock.
"""

from __future__ import annotations

import contextvars
import json
import os
import threading
import time
from typing import Any

_WRITE_LOCK = threading.Lock()


class Trace:
    def __init__(self, path: str | None = None, model: str = ""):
        self.path = path if path is not None else os.environ.get("TDAQ_TRACE")
        self.model = model
        self._ctx_calls: contextvars.ContextVar[list[dict[str, Any]] | None] = (
            contextvars.ContextVar(f"tdaq_trace_calls_{id(self)}", default=None)
        )
        self._ctx_start: contextvars.ContextVar[float | None] = contextvars.ContextVar(
            f"tdaq_trace_start_{id(self)}", default=None
        )
        self._fallback_calls: list[dict[str, Any]] = []
        self._fallback_t: float = time.monotonic()

    @property
    def calls(self) -> list[dict[str, Any]]:
        c = self._ctx_calls.get()
        return c if c is not None else self._fallback_calls

    def record(self, name: str, args: dict[str, Any], result: Any) -> None:
        t0 = self._ctx_start.get()
        if t0 is None:
            t0 = self._fallback_t
        entry = {
            "tool": name,
            "args": args,
            "seconds": round(time.monotonic() - t0, 2),
            "available": result.get("available") if isinstance(result, dict) else None,
            "chars": len(json.dumps(result, default=str)),
        }
        c = self._ctx_calls.get()
        if c is not None:
            c.append(entry)
        else:
            self._fallback_calls.append(entry)

    def start(self) -> None:
        now = time.monotonic()
        calls: list[dict[str, Any]] = []
        self._ctx_calls.set(calls)
        self._ctx_start.set(now)
        self._fallback_calls = calls
        self._fallback_t = now

    def write(self, question: str, result: Any) -> None:
        if not self.path:
            return
        t0 = self._ctx_start.get()
        if t0 is None:
            t0 = self._fallback_t
        judge_telemetry = list(getattr(result, "judge_telemetry", ()) or ())
        line = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "model": self.model,
            "question": question,
            "answer": result.text,
            "checks": result.checks,
            "ungrounded": result.ungrounded,
            "blocked": bool(getattr(result, "blocked", False)),
            "judge_calls": len(judge_telemetry),
            "judge_tokens": sum(int(getattr(t, "total_tokens", 0) or 0) for t in judge_telemetry),
            "judge_latency_ms": round(
                sum(float(getattr(t, "latency_ms", 0.0) or 0.0) for t in judge_telemetry),
                2,
            ),
            "calls": list(self.calls),
            "seconds": round(time.monotonic() - t0, 2),
        }
        try:
            with _WRITE_LOCK, open(self.path, "a") as f:
                f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass
