"""Traces: one JSON line per question, with every tool call, the checks that fired and the
answer, so a run can be inspected and compared later.  Set TDAQ_TRACE to a file to enable.

Uses contextvars so concurrent async requests never cross-contaminate tool call lists (ISS-019).
"""

import contextvars
import json
import os
import threading
import time

_WRITE_LOCK = threading.Lock()


class Trace:
    def __init__(self, path: str | None = None, model: str = ""):
        self.path = path if path is not None else os.environ.get("TDAQ_TRACE")
        self.model = model
        self._ctx_calls: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar(
            f"tdaq_trace_calls_{id(self)}", default=None
        )
        self._ctx_start: contextvars.ContextVar[float | None] = contextvars.ContextVar(
            f"tdaq_trace_start_{id(self)}", default=None
        )
        self._fallback_calls: list[dict] = []
        self._fallback_t: float = time.monotonic()

    @property
    def calls(self) -> list[dict]:
        c = self._ctx_calls.get()
        return c if c is not None else self._fallback_calls

    def record(self, name: str, args: dict, result) -> None:
        t0 = self._ctx_start.get()
        if t0 is None:
            t0 = self._fallback_t
        entry = {
            "tool": name, "args": args,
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
        calls: list[dict] = []
        self._ctx_calls.set(calls)
        self._ctx_start.set(now)
        self._fallback_calls = calls
        self._fallback_t = now

    def write(self, question: str, result) -> None:
        if not self.path:
            return
        t0 = self._ctx_start.get()
        if t0 is None:
            t0 = self._fallback_t
        line = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "model": self.model,
                "question": question, "answer": result.text, "checks": result.checks,
                "ungrounded": result.ungrounded,
                "zone_fixes": result.zone_fixes, "calls": list(self.calls),
                "seconds": round(time.monotonic() - t0, 2)}
        try:
            with _WRITE_LOCK, open(self.path, "a") as f:
                f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass
