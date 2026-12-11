"""Traces: one JSON line per question, with every tool call, the checks that fired and the
answer, so a run can be inspected and compared later.  Set TDAQ_TRACE to a file to enable.
"""

import json
import os
import time


class Trace:
    def __init__(self, path: str | None = None, model: str = ""):
        self.path = path if path is not None else os.environ.get("TDAQ_TRACE")
        self.model, self.calls, self._t = model, [], time.monotonic()

    def record(self, name: str, args: dict, result) -> None:
        self.calls.append({"tool": name, "args": args,
                           "seconds": round(time.monotonic() - self._t, 2),
                           "available": result.get("available") if isinstance(result, dict) else None,
                           "chars": len(json.dumps(result, default=str))})

    def start(self) -> None:
        self.calls, self._t = [], time.monotonic()

    def write(self, question: str, result) -> None:
        if not self.path:
            return
        line = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "model": self.model,
                "question": question, "answer": result.text, "checks": result.checks,
                "ungrounded": result.ungrounded,
                "zone_fixes": result.zone_fixes, "calls": self.calls,
                "seconds": round(time.monotonic() - self._t, 2)}
        with open(self.path, "a") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
