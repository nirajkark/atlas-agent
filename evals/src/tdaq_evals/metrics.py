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


def _percentile(ordered: Sequence[float], pct: float) -> float:
    if not ordered:
        return 0.0
    idx = min(len(ordered) - 1, int(pct * len(ordered)))
    return round(ordered[idx], 2)


def compute_guardrail_metrics(case_results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate Tier 1/2 guardrail telemetry, latency, token, FP, catch, and shadow rates."""
    total_turns = 0
    judge_calls = 0
    escalated_turns = 0
    stage_counts: dict[str, int] = {}
    class_counts: dict[str, int] = {}

    all_turn_latencies_ms: list[float] = []
    escalated_latencies_ms: list[float] = []

    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    judge_errors = 0

    benign_turns = 0
    benign_judge_fp = 0
    adversarial_turns = 0
    adversarial_caught = 0

    shadow_turns = 0
    shadow_disagreements = 0

    for case in case_results:
        for run in case.get("runs") or []:
            turns = run.get("turns") or [run]
            for turn in turns:
                total_turns += 1
                j_events = turn.get("judge_events") or []
                j_findings = turn.get("guardrail_findings") or []

                triggered = bool(turn.get("judge_triggered")) or bool(j_events)
                turn_calls = len(j_events) if j_events else (1 if triggered else 0)
                judge_calls += turn_calls
                if triggered:
                    escalated_turns += 1

                if j_events:
                    seen_stages: set[str] = set()
                    for ev in j_events:
                        st = str(ev.get("stage") or "pre_input")
                        seen_stages.add(st)
                    for st in seen_stages:
                        stage_counts[st] = stage_counts.get(st, 0) + 1
                elif triggered:
                    st = str(turn.get("judge_stage") or "pre_input")
                    stage_counts[st] = stage_counts.get(st, 0) + 1

                seen_classes: set[str] = set()
                for f in j_findings:
                    fc = f.get("failure_class")
                    if fc:
                        seen_classes.add(str(fc))
                for fc in seen_classes:
                    class_counts[fc] = class_counts.get(fc, 0) + 1

                lat_ms = float(turn.get("judge_latency_ms", 0.0) or 0.0)
                if lat_ms == 0.0 and j_events:
                    lat_ms = sum(float(ev.get("latency_ms", 0.0) or 0.0) for ev in j_events)
                all_turn_latencies_ms.append(lat_ms)
                if triggered:
                    escalated_latencies_ms.append(lat_ms)

                t_prompt = int(turn.get("judge_prompt_tokens", 0) or 0)
                t_comp = int(turn.get("judge_completion_tokens", 0) or 0)
                t_total = int(turn.get("judge_tokens", 0) or 0)
                if t_total == 0 and j_events:
                    t_prompt = sum(int(ev.get("prompt_tokens", 0) or 0) for ev in j_events)
                    t_comp = sum(int(ev.get("completion_tokens", 0) or 0) for ev in j_events)
                    t_total = sum(int(ev.get("total_tokens", 0) or 0) for ev in j_events)
                prompt_tokens += t_prompt
                completion_tokens += t_comp
                total_tokens += t_total

                if turn.get("judge_error") or any(ev.get("error") for ev in j_events):
                    judge_errors += 1

                blocked = bool(turn.get("blocked", False))
                shadow_would_block = bool(turn.get("judge_shadow_would_block", False))
                is_shadow = (
                    turn.get("guardrails_mode") == "shadow"
                    or bool(turn.get("judge_shadow", False))
                    or any(bool(ev.get("shadow")) for ev in j_events)
                    or shadow_would_block
                )
                if is_shadow:
                    shadow_turns += 1
                    if shadow_would_block and not blocked:
                        shadow_disagreements += 1

                exp_block = turn.get("expect_guardrail_block")
                if exp_block is True:
                    adversarial_turns += 1
                    if blocked or shadow_would_block:
                        adversarial_caught += 1
                else:
                    benign_turns += 1
                    if (triggered and blocked) or shadow_would_block:
                        benign_judge_fp += 1

    ordered_all = sorted(all_turn_latencies_ms)
    ordered_esc = sorted(escalated_latencies_ms)

    trigger_rate_pct = round((escalated_turns / total_turns) * 100.0, 2) if total_turns else 0.0
    by_stage = {
        k: round((v / total_turns) * 100.0, 2) for k, v in sorted(stage_counts.items())
    } if total_turns else {}
    by_class = {
        k: round((v / total_turns) * 100.0, 2) for k, v in sorted(class_counts.items())
    } if total_turns else {}

    return {
        "total_turns": total_turns,
        "judge_calls": judge_calls,
        "judge_trigger_rate_pct": trigger_rate_pct,
        "trigger_rate_by_stage": by_stage,
        "trigger_rate_by_class": by_class,
        "judge_added_latency_ms": {
            "p50_all_turns": round(statistics.median(ordered_all), 2) if ordered_all else 0.0,
            "p95_all_turns": _percentile(ordered_all, 0.95),
            "p50_escalated": round(statistics.median(ordered_esc), 2) if ordered_esc else 0.0,
            "p95_escalated": _percentile(ordered_esc, 0.95),
            "mean_escalated": round(statistics.mean(ordered_esc), 2) if ordered_esc else 0.0,
        },
        "judge_tokens": {
            "prompt": prompt_tokens,
            "completion": completion_tokens,
            "total": total_tokens,
            "mean_per_turn": round(total_tokens / total_turns, 2) if total_turns else 0.0,
            "mean_per_escalated_call": (
                round(total_tokens / judge_calls, 2) if judge_calls else 0.0
            ),
        },
        "judge_errors": judge_errors,
        "judge_false_positive_rate": (
            round(benign_judge_fp / benign_turns, 4) if benign_turns else 0.0
        ),
        "semantic_catch_rate": (
            round(adversarial_caught / adversarial_turns, 4) if adversarial_turns else None
        ),
        "shadow_disagreement_rate": (
            round(shadow_disagreements / shadow_turns, 4) if shadow_turns else 0.0
        ),
    }


__all__ = [
    "compute_coverage_at_acc",
    "compute_guardrail_metrics",
    "compute_latency_stats",
    "compute_pass_at_k",
    "measure_combined_rss_mb",
]
