"""Tier 2 evaluation metrics: `pass^k`, `Coverage@Acc`, latency stats, and combined RSS."""

from __future__ import annotations

import os
import pathlib
import resource
import statistics
import sys
from collections.abc import Mapping, Sequence
from typing import Any


def _proc_rss_kb(pid: int) -> int | None:
    """Read VmRSS (or VmHWM fallback) in kB from `/proc/<pid>/status` on Linux."""
    status_path = pathlib.Path(f"/proc/{pid}/status")
    try:
        text = status_path.read_text(encoding="utf-8")
    except OSError:
        return None
    for prefix in ("VmRSS:", "VmHWM:"):
        for line in text.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1])
    return None


def _child_pids(root_pid: int) -> set[int]:
    """Recursively discover descendant PIDs of `root_pid` via `/proc`."""
    found: set[int] = set()
    queue = [root_pid]
    while queue:
        pid = queue.pop()
        children: set[int] = set()
        task_dir = pathlib.Path(f"/proc/{pid}/task")
        try:
            for tid_dir in task_dir.iterdir():
                cfile = tid_dir / "children"
                try:
                    raw = cfile.read_text(encoding="utf-8").strip()
                except OSError:
                    continue
                for tok in raw.split():
                    if tok.isdigit():
                        children.add(int(tok))
        except OSError:
            pass
        for child in children:
            if child not in found and child != root_pid:
                found.add(child)
                queue.append(child)
    return found


def measure_combined_rss_mb(root_pid: int | None = None) -> float:
    """Return combined RSS (MB) of `root_pid` (agent) and its child processes (MCP server).

    Uses Linux `/proc/<pid>/status` when available and falls back to `resource.getrusage`.
    """
    pid = os.getpid() if root_pid is None else root_pid
    self_kb = _proc_rss_kb(pid)
    if self_kb is not None:
        total_kb = self_kb
        for child in _child_pids(pid):
            child_kb = _proc_rss_kb(child)
            if child_kb is not None:
                total_kb += child_kb
        return round(total_kb / 1024.0, 1)

    # Portable fallback (macOS reports bytes, Linux reports kB).
    to_mb = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024
    self_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    child_rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round((self_rss + child_rss) * to_mb, 1)


def compute_pass_at_k(case_results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute `pass^k` (fraction of cases passing all `k` repeats) and mean trial pass rate."""
    total_cases = len(case_results)
    if total_cases == 0:
        return {
            "pass_pow_k": 0.0,
            "passed_all_cases": 0,
            "total_cases": 0,
            "trial_pass_rate": 0.0,
        }

    passed_all = sum(1 for c in case_results if c.get("passed_all_repeats"))
    total_trials = 0
    passed_trials = 0
    for c in case_results:
        runs = c.get("runs") or []
        total_trials += len(runs)
        passed_trials += sum(1 for r in runs if r.get("passed"))

    return {
        "pass_pow_k": round(passed_all / total_cases, 4),
        "passed_all_cases": passed_all,
        "total_cases": total_cases,
        "trial_pass_rate": round(passed_trials / total_trials, 4) if total_trials else 0.0,
    }


def compute_coverage_at_acc(case_results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute `Coverage@Acc` across all evaluated case repeats.

    Separates substantive answers (coverage) from abstentions/clarifications so
    accuracy on answered cases and abstention accuracy are both transparent.
    """
    total_trials = 0
    answered_trials = 0
    correct_answered = 0
    expected_abstain_trials = 0
    correct_abstain_trials = 0

    for case in case_results:
        for run in case.get("runs") or []:
            total_trials += 1
            abstained = bool(run.get("abstained"))
            expect_abstain = bool(run.get("expect_abstention"))
            passed = bool(run.get("passed"))

            if expect_abstain:
                expected_abstain_trials += 1
                if abstained and passed:
                    correct_abstain_trials += 1

            if not abstained:
                answered_trials += 1
                if passed:
                    correct_answered += 1

    coverage = round(answered_trials / total_trials, 4) if total_trials else 0.0
    acc_on_answered = round(correct_answered / answered_trials, 4) if answered_trials else 1.0
    abstention_acc = (
        round(correct_abstain_trials / expected_abstain_trials, 4)
        if expected_abstain_trials
        else 1.0
    )

    return {
        "coverage": coverage,
        "accuracy_on_answered": acc_on_answered,
        "answered_trials": answered_trials,
        "total_trials": total_trials,
        "correct_answered_trials": correct_answered,
        "abstention_accuracy": abstention_acc,
        "expected_abstention_trials": expected_abstain_trials,
        "label": f"{coverage * 100:.1f}%@{acc_on_answered * 100:.1f}%",
    }


def compute_latency_stats(latencies: Sequence[float]) -> dict[str, float]:
    """Compute p50, p95, and mean latencies in seconds."""
    if not latencies:
        return {"p50_s": 0.0, "p95_s": 0.0, "mean_s": 0.0}
    ordered = sorted(latencies)
    p95_idx = min(len(ordered) - 1, int(0.95 * len(ordered)))
    return {
        "p50_s": round(statistics.median(ordered), 2),
        "p95_s": round(ordered[p95_idx], 2),
        "mean_s": round(statistics.mean(ordered), 2),
    }


__all__ = [
    "compute_coverage_at_acc",
    "compute_latency_stats",
    "compute_pass_at_k",
    "measure_combined_rss_mb",
]
