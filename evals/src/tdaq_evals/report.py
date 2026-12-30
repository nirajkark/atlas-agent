"""Summary aggregation, Markdown rendering, and timestamped report writer for Tier 2 evals."""

from __future__ import annotations

import json
import pathlib
import statistics
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from .metrics import (
    compute_coverage_at_acc,
    compute_guardrail_metrics,
    compute_latency_stats,
    compute_pass_at_k,
)
from .paths import DEFAULT_OUTPUT_DIR


def summarize_suite(
    *,
    service: str,
    model: str,
    repeats: int,
    seed: int,
    turn_mode: str,
    case_results: Sequence[Mapping[str, Any]],
    all_latencies: Sequence[float],
    all_call_counts: Sequence[int],
    peak_combined_rss_mb: float,
    timestamp_utc: str | None = None,
    guardrails_mode: str = "deterministic",
    judge_model: str | None = None,
) -> dict[str, Any]:
    """Build the complete JSON-serializable benchmark report summary."""
    n_cases = len(case_results)
    pass_metrics = compute_pass_at_k(case_results)
    cov_metrics = compute_coverage_at_acc(case_results)
    lat_metrics = compute_latency_stats(all_latencies)
    guardrail_metrics = compute_guardrail_metrics(case_results)

    completed_cases = sum(1 for c in case_results if c.get("all_completed"))
    tool_ok_cases = sum(1 for c in case_results if c.get("tool_expect_ok"))
    tool_seq_consistent = sum(1 for c in case_results if c.get("tool_seq_consistent"))
    text_consistent = sum(1 for c in case_results if c.get("text_consistent"))

    summary = {
        "timestamp_utc": timestamp_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "service": service,
        "model": model,
        "repeats": repeats,
        "seed": seed,
        "turn_mode": turn_mode,
        "guardrails_mode": guardrails_mode,
        "judge_model": judge_model,
        "cases": n_cases,
        "pass_pow_k": pass_metrics["pass_pow_k"],
        "pass_pow_k_fraction": f"{pass_metrics['passed_all_cases']}/{n_cases}",
        "trial_pass_rate": pass_metrics["trial_pass_rate"],
        "coverage_at_acc": cov_metrics,
        "guardrail_metrics": guardrail_metrics,
        "completion_rate": f"{completed_cases}/{n_cases}",
        "tool_expectation_rate": f"{tool_ok_cases}/{n_cases}",
        "tool_seq_consistency": f"{tool_seq_consistent}/{n_cases}",
        "exact_text_consistency": f"{text_consistent}/{n_cases}",
        "p50_latency_s": lat_metrics["p50_s"],
        "p95_latency_s": lat_metrics["p95_s"],
        "avg_tool_calls": round(statistics.mean(all_call_counts), 2) if all_call_counts else 0.0,
        "peak_combined_rss_mb": peak_combined_rss_mb,
    }
    return {"summary": summary, "results": list(case_results)}


def render_markdown_report(report: Mapping[str, Any]) -> str:
    """Render a human-readable Markdown benchmark report from `summarize_suite` output."""
    s = report["summary"]
    cov = s["coverage_at_acc"]
    gm = s.get("guardrail_metrics") or compute_guardrail_metrics(report.get("results", []))
    g_lat = gm["judge_added_latency_ms"]
    g_tok = gm["judge_tokens"]
    catch_str = (
        f"{gm['semantic_catch_rate'] * 100:.1f}%"
        if gm["semantic_catch_rate"] is not None
        else "N/A (no adversarial cases)"
    )
    g_mode = s.get("guardrails_mode", "deterministic")
    j_model = s.get("judge_model") or "none"

    lines = [
        f"# Tier 2 Live Evaluation Report — `{s['service']}` (`{s['model']}`)",
        "",
        f"- **Timestamp (UTC):** `{s['timestamp_utc']}`",
        f"- **Service:** `{s['service']}` | **Turn mode:** `{s['turn_mode']}`",
        f"- **Model:** `{s['model']}` | **Repeats:** `{s['repeats']}` | **Seed:** `{s['seed']}`",
        f"- **Guardrails mode:** `{g_mode}` | **Judge model:** `{j_model}`",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Cases | {s['cases']} |",
        f"| `pass^{s['repeats']}` | {s['pass_pow_k']:.4f} ({s['pass_pow_k_fraction']}) |",
        f"| Trial pass rate | {s['trial_pass_rate']:.4f} |",
        f"| `Coverage@Acc` | {cov['label']} "
        f"(coverage={cov['coverage']:.4f}, acc_on_answered={cov['accuracy_on_answered']:.4f}) |",
        f"| Abstention accuracy | {cov['abstention_accuracy']:.4f} |",
        f"| Completion rate | {s['completion_rate']} |",
        f"| Tool expectation rate | {s['tool_expectation_rate']} |",
        f"| Tool-sequence consistency | {s['tool_seq_consistency']} |",
        f"| Exact normalized text consistency | {s['exact_text_consistency']} |",
        f"| Latency p50 / p95 (s) | {s['p50_latency_s']} / {s['p95_latency_s']} |",
        f"| Avg tool calls / turn | {s['avg_tool_calls']} |",
        f"| Peak combined RSS (agent + MCP server, MB) | {s['peak_combined_rss_mb']} |",
        "",
        "## Guardrail Telemetry",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Guardrails mode / Judge model | `{g_mode}` / `{j_model}` |",
        f"| Judge calls / Trigger rate | {gm['judge_calls']} / {gm['judge_trigger_rate_pct']:.2f}% "
        f"(over {gm['total_turns']} turns) |",
        f"| Judge added latency p50 / p95 (all turns, ms) | "
        f"{g_lat['p50_all_turns']} / {g_lat['p95_all_turns']} |",
        f"| Judge added latency p50 / p95 / mean (escalated, ms) | "
        f"{g_lat['p50_escalated']} / {g_lat['p95_escalated']} / {g_lat['mean_escalated']} |",
        f"| Judge tokens total (prompt / completion) | "
        f"{g_tok['total']} ({g_tok['prompt']} / {g_tok['completion']}) |",
        f"| Judge tokens mean / turn & mean / escalated call | "
        f"{g_tok['mean_per_turn']} / {g_tok['mean_per_escalated_call']} |",
        f"| Judge errors | {gm['judge_errors']} |",
        f"| Judge false-positive rate | {gm['judge_false_positive_rate'] * 100:.2f}% |",
        f"| Semantic catch rate | {catch_str} |",
        f"| Shadow disagreement rate | {gm['shadow_disagreement_rate'] * 100:.2f}% |",
        "",
        "## Per-Case Results",
        "",
        "| Case ID | Mode | Category | pass^k | Completed | Tool Seq Consistent | Text Consistent |",
        "|---|---|---|---|---|---|---|",
    ]

    for item in report.get("results", []):
        p_icon = "PASS" if item.get("passed_all_repeats") else "FAIL"
        c_icon = "yes" if item.get("all_completed") else "no"
        t_icon = "yes" if item.get("tool_seq_consistent") else "no"
        x_icon = "yes" if item.get("text_consistent") else "no"
        lines.append(
            f"| `{item['id']}` | {item.get('turn_mode', 'single')} | "
            f"{item.get('category', 'general')} | {p_icon} | {c_icon} | {t_icon} | {x_icon} |"
        )

    failures = [item for item in report.get("results", []) if not item.get("passed_all_repeats")]
    if failures:
        lines.extend(["", "## Failure Details", ""])
        for item in failures:
            lines.append(f"### `{item['id']}`")
            for run in item.get("runs", []):
                if not run.get("passed"):
                    reasons = "; ".join(run.get("failure_reasons") or ["unknown failure"])
                    lines.append(f"- Repeat {run.get('repeat')}: {reasons}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_reports(
    report: Mapping[str, Any],
    output_dir: pathlib.Path = DEFAULT_OUTPUT_DIR,
    *,
    stamp: str | None = None,
) -> tuple[pathlib.Path, pathlib.Path]:
    """Write timestamped `.json` and `.md` reports into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    s = report["summary"]
    ts = stamp or datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    safe_model = str(s["model"]).replace("/", "_").replace(":", "_")
    base = f"{ts}-{s['service']}-{safe_model}"
    json_path = output_dir / f"{base}.json"
    md_path = output_dir / f"{base}.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


__all__ = [
    "render_markdown_report",
    "summarize_suite",
    "write_reports",
]
