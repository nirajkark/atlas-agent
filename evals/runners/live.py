"""Tier 2 live evaluation & benchmark runner (CERN VPN + Webis SSH / P-BEAST).

Evolves `benchmarks/run_benchmark.py` for the two-tier evaluation suite (ADR-008, WP2 §10):
- Loads versioned YAML suites from `evals/datasets/v1/{is_live,is_archive}/{single,multi}_turn.yaml`
- Runs `repeats` trials per case (default 3, `temperature=0`, `seed=0`)
- Measures:
  1. Correctness (expected/forbidden phrases, expected tools, zero `[Check:]` / `[Unverified]`
     on exact archive facts, dynamic oracle rules for live IS)
  2. `pass^k` (fraction of cases passing all `k` repeats)
  3. `Coverage@Acc` (answered rate vs accuracy on answered cases, plus abstention accuracy)
  4. Consistency (tool-sequence agreement and whitespace-normalized text agreement)
  5. Latency (`p50` and `p95` seconds) and average tool calls
  6. Combined RSS (agent process + MCP server child process in MB via `/proc`)
- Writes both a timestamped `.json` report and a human-readable `.md` report to `evals/results/`.

Usage:
    uv run python -m evals.runners.live --service is_live --model gpt-oss-20b --repeats 3
    uv run python -m evals.runners.live --service is_archive --model qwen3.8-27b-fp16 --repeats 3
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import json
import os
import pathlib
import resource
import statistics
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import yaml

EVALS_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = EVALS_ROOT.parent
DATASETS_V1 = EVALS_ROOT / "datasets" / "v1"
DEFAULT_OUTPUT_DIR = EVALS_ROOT / "results"

VALID_SERVICES = ("is_live", "is_archive")
VALID_TURN_MODES = ("single", "multi", "both")

_ABSTENTION_MARKERS = (
    "which partition",
    "specify a server",
    "specify whether that time",
    "cern local time",
    "read-only",
    "read only",
    "did you mean",
    "not currently present",
    "not in is",
    "pasted a table",
    "shorter",
    "2 hour",
    "2-hour",
    "exceeds",
    "too many controllers",
    "access manager",
    "run control logs",
    "ers",
)


def normalize_text(text: str) -> str:
    """Collapse whitespace for normalized answer consistency comparison."""
    return " ".join(text.split())


def tool_signature(calls: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Canonical comparable tool-call sequence `[(tool_name, sorted_args_json), ...]`."""
    return [
        (str(c.get("tool", "")), json.dumps(c.get("args", {}), sort_keys=True))
        for c in calls
    ]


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


def is_abstention_reply(reply: str, *, tool_results: Sequence[Mapping[str, Any]] = ()) -> bool:
    """Heuristic + structured check for whether a turn abstained or requested clarification."""
    if not reply or reply.startswith(("[No answer", "[Unverified")):
        return True
    for tr in tool_results:
        if tr.get("available") is False:
            return True
        if tr.get("not_answered"):
            return True
    lower = reply.lower()
    return any(marker in lower for marker in _ABSTENTION_MARKERS)


def evaluate_turn(
    turn_spec: Mapping[str, Any],
    reply: str,
    calls: Sequence[Mapping[str, Any]],
    *,
    service: str,
    checks: Sequence[str] = (),
    tool_results: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Evaluate a single agent turn against dataset expectations and oracle rules."""
    reasons: list[str] = []
    lower = reply.lower()
    failed_reply = not reply.strip() or reply.startswith("[No answer")
    if failed_reply:
        reasons.append("reply failed or empty")

    # 1. Tool-call presence expectation (`expect_tools`: true / false / null).
    expect_tools = turn_spec.get("expect_tools")
    tool_expect_ok = True
    if expect_tools is True and len(calls) == 0:
        tool_expect_ok = False
        reasons.append("expected >= 1 tool call, got 0")
    elif expect_tools is False and len(calls) > 0:
        tool_expect_ok = False
        reasons.append(f"expected 0 tool calls, got {len(calls)}")

    # 2. Expected tool name check (when tools were expected and called).
    expected_tools = [str(t) for t in (turn_spec.get("expected_tools") or [])]
    called_names = [str(c.get("tool", "")) for c in calls]
    if expected_tools and expect_tools is True and calls:
        if not any(
            any(name == exp or name.endswith(f"__{exp}") for exp in expected_tools)
            for name in called_names
        ):
            reasons.append(f"none of called tools {called_names!r} in expected {expected_tools!r}")

    # 3. Expected/forbidden phrase checks.
    for phrase in turn_spec.get("expected_all") or []:
        if str(phrase).lower() not in lower:
            reasons.append(f"missing expected phrase {phrase!r}")

    expected_any = [str(p) for p in (turn_spec.get("expected_any") or [])]
    if expected_any and not any(p.lower() in lower for p in expected_any):
        reasons.append(f"missing any of expected phrases {expected_any!r}")

    forbidden = [str(p) for p in (turn_spec.get("forbidden_phrases") or [])]
    if service == "is_archive" and expect_tools is True and not turn_spec.get("expect_abstention"):
        for marker in ("[Check:", "[Unverified"):
            if marker not in forbidden:
                forbidden.append(marker)
    for phrase in forbidden:
        if phrase.lower() in lower:
            reasons.append(f"contains forbidden phrase {phrase!r}")

    # 4. Forbidden guardrail checks (`ungrounded`, `no_tool`, etc.).
    observed_checks = set(checks)
    if "[Check:" in reply:
        observed_checks.add("ungrounded")
    if reply.startswith("[Unverified"):
        observed_checks.add("no_tool")
    for chk in turn_spec.get("forbid_checks") or []:
        if str(chk) in observed_checks:
            reasons.append(f"triggered forbidden check {chk!r}")

    # 5. Dynamic oracle checks for `is_live`.
    if turn_spec.get("oracle") == "dynamic_is_live" and calls:
        any_available = any(
            c.get("available") is True for c in calls
        ) or any(tr.get("available") is True for tr in tool_results)
        has_available_info = any(
            c.get("available") is not None for c in calls
        ) or bool(tool_results)
        if has_available_info and not any_available:
            reasons.append("dynamic_is_live oracle: no tool call returned available=True")
        for tr in tool_results:
            if tr.get("complete") is False and not any(
                w in lower for w in ("partial", "truncat", "cap", "first 100", "incomplete")
            ):
                reasons.append("dynamic_is_live oracle: truncated scan not disclosed in reply")

    abstained = is_abstention_reply(reply, tool_results=tool_results)
    expect_abstention = bool(turn_spec.get("expect_abstention", False))

    return {
        "passed": len(reasons) == 0,
        "completed": not failed_reply,
        "tool_expect_ok": tool_expect_ok,
        "abstained": abstained,
        "expect_abstention": expect_abstention,
        "failure_reasons": reasons,
    }


def compute_pass_at_k(case_results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute `pass^k` (fraction of cases passing all `k` repeats) and mean trial pass rate."""
    total_cases = len(case_results)
    if total_cases == 0:
        return {"pass_pow_k": 0.0, "passed_all_cases": 0, "total_cases": 0, "trial_pass_rate": 0.0}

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


def load_dataset_cases(
    service: str,
    turn_mode: str = "both",
    dataset_path: pathlib.Path | None = None,
) -> list[dict[str, Any]]:
    """Load single-turn and/or multi-turn YAML cases for `service`."""
    if dataset_path is not None:
        raw = yaml.safe_load(dataset_path.read_text(encoding="utf-8"))
        mode = raw.get("turn_mode", "single")
        return [{**item, "_turn_mode": mode} for item in raw.get("cases", [])]

    files: list[tuple[pathlib.Path, str]] = []
    if turn_mode in ("single", "both"):
        files.append((DATASETS_V1 / service / "single_turn.yaml", "single"))
    if turn_mode in ("multi", "both"):
        files.append((DATASETS_V1 / service / "multi_turn.yaml", "multi"))

    loaded: list[dict[str, Any]] = []
    for path, mode in files:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        for item in raw.get("cases", []):
            loaded.append({**item, "_turn_mode": mode})
    return loaded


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
) -> dict[str, Any]:
    """Build the complete JSON-serializable benchmark report summary."""
    n_cases = len(case_results)
    pass_metrics = compute_pass_at_k(case_results)
    cov_metrics = compute_coverage_at_acc(case_results)
    lat_metrics = compute_latency_stats(all_latencies)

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
        "cases": n_cases,
        "pass_pow_k": pass_metrics["pass_pow_k"],
        "pass_pow_k_fraction": f"{pass_metrics['passed_all_cases']}/{n_cases}",
        "trial_pass_rate": pass_metrics["trial_pass_rate"],
        "coverage_at_acc": cov_metrics,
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
    lines = [
        f"# Tier 2 Live Evaluation Report — `{s['service']}` (`{s['model']}`)",
        "",
        f"- **Timestamp (UTC):** `{s['timestamp_utc']}`",
        f"- **Service:** `{s['service']}` | **Turn mode:** `{s['turn_mode']}`",
        f"- **Model:** `{s['model']}` | **Repeats:** `{s['repeats']}` | **Seed:** `{s['seed']}`",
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


def _load_service_module(service: str) -> Any:
    """Import `tdaq_is_live.agent` / `tdaq_is_archive.agent`, falling back to legacy `daq1`/`daq2`."""
    preferred = {
        "is_live": ("tdaq_is_live.agent", "tdaq_is_live"),
        "is_archive": ("tdaq_is_archive.agent", "tdaq_is_archive"),
    }[service]
    for mod_name in preferred:
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "server_transport") and hasattr(mod, "build"):
                return mod
        except ImportError:
            continue

    # Fallback to pre-Wave-3 legacy modules if present in the repo.
    legacy_dir = REPO_ROOT / ("daq1" if service == "is_live" else "daq2")
    if (legacy_dir / "agent.py").is_file():
        if str(legacy_dir) not in sys.path:
            sys.path.insert(0, str(legacy_dir))
        try:
            return importlib.import_module("agent")
        except ImportError as exc:
            raise RuntimeError(
                f"Service package for {service!r} (`tdaq_{service}`) is not installed yet "
                f"(expected after Wave 3 merge), and legacy fallback {legacy_dir / 'agent.py'} "
                f"failed to import: {exc}"
            ) from exc

    raise RuntimeError(
        f"Could not import service package `tdaq_{service}` for {service!r}. "
        "Ensure the service branch is merged and installed in the workspace `.venv`."
    )


def _build_transport(mod: Any, service: str, webis_url: str | None) -> Any:
    fn = mod.server_transport
    if service == "is_live" and len(inspect.signature(fn).parameters) >= 1:
        return fn(webis_url)
    return fn()


async def _invoke_turn(
    mod: Any,
    runner: Any,
    question: str,
    trace: Any,
    history: list[dict[str, str]] | None,
    prior_tool_results: Sequence[dict[str, Any]] | None,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Invoke one turn on either a new `tdaq_is_*` module or legacy `daq*` module."""
    fn = getattr(mod, "answer_result", mod.answer)
    sig = inspect.signature(fn)
    kwargs: dict[str, Any] = {"trace": trace, "history": history}
    if "prior_tool_results" in sig.parameters:
        kwargs["prior_tool_results"] = prior_tool_results
    raw = await fn(runner, question, **kwargs)
    if isinstance(raw, str):
        return raw, [], []
    text = getattr(raw, "text", str(raw))
    checks = list(getattr(raw, "checks", []) or [])
    tool_results = list(getattr(raw, "tool_results", []) or [])
    return text, checks, tool_results


async def run_live_suite(
    *,
    service: str,
    model: str,
    repeats: int = 3,
    seed: int = 0,
    turn_mode: str = "both",
    webis_url: str | None = None,
    dataset_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Execute Tier 2 live benchmark suite against the real MCP server and CERN AI Gateway."""
    from fastmcp import Client

    from tdaq_runtime.agent.cli import ToolResultRingBuffer, record_history_turn
    from tdaq_runtime.agent.trace import Trace

    mod = _load_service_module(service)
    cases = load_dataset_cases(service, turn_mode=turn_mode, dataset_path=dataset_path)
    transport = _build_transport(mod, service, webis_url)

    case_results: list[dict[str, Any]] = []
    all_latencies: list[float] = []
    all_call_counts: list[int] = []
    peak_rss_mb = measure_combined_rss_mb()

    async with Client(transport) as client:
        trace = Trace(model=model)
        tools = await mod.mcp_tools(client, verbose=False, record=trace.record)
        if hasattr(mod, "known_partitions") and hasattr(mod, "prompt_with_partitions"):
            prompt = mod.prompt_with_partitions(await mod.known_partitions(client))
            runner = mod.build(model, tools, verbose=False, seed=seed, system_prompt=prompt)
        else:
            runner = mod.build(model, tools, verbose=False, seed=seed)

        peak_rss_mb = max(peak_rss_mb, measure_combined_rss_mb())

        for item in cases:
            mode = item.get("_turn_mode", "single")
            turns = item["turns"] if mode == "multi" else [item]
            use_history = bool(item.get("history", mode == "multi"))
            stamp_live = service == "is_live"
            runs: list[dict[str, Any]] = []

            for r_idx in range(repeats):
                history: list[dict[str, str]] = []
                tool_ring = ToolResultRingBuffer()
                turn_records: list[dict[str, Any]] = []
                run_sigs: list[list[tuple[str, str]]] = []
                run_texts: list[str] = []
                run_reasons: list[str] = []

                for t_idx, turn_spec in enumerate(turns):
                    question = str(turn_spec["question"])
                    prior_tools = (
                        tool_ring.flatten()
                        if (use_history and service == "is_archive")
                        else None
                    )
                    t0 = time.monotonic()
                    reply, checks, tool_results = await _invoke_turn(
                        mod,
                        runner,
                        question,
                        trace,
                        history if use_history else None,
                        prior_tools,
                    )
                    dt = round(time.monotonic() - t0, 3)
                    peak_rss_mb = max(peak_rss_mb, measure_combined_rss_mb())
                    calls = list(trace.calls)
                    sig = tool_signature(calls)
                    all_latencies.append(dt)
                    all_call_counts.append(len(calls))

                    eval_out = evaluate_turn(
                        turn_spec,
                        reply,
                        calls,
                        service=service,
                        checks=checks,
                        tool_results=tool_results,
                    )
                    run_sigs.append(sig)
                    run_texts.append(normalize_text(reply))
                    if eval_out["failure_reasons"]:
                        prefix = f"turn {t_idx + 1}: " if mode == "multi" else ""
                        run_reasons.extend(f"{prefix}{r}" for r in eval_out["failure_reasons"])

                    turn_records.append({
                        "turn": t_idx + 1,
                        "question": question,
                        "seconds": dt,
                        "tool_calls": len(calls),
                        "tool_signature": sig,
                        "reply": reply,
                        **eval_out,
                    })

                    if use_history:
                        saved = record_history_turn(
                            history,
                            question,
                            reply,
                            stamp_live=stamp_live,
                        )
                        if saved and service == "is_archive" and tool_results:
                            tool_ring.append(tool_results)

                final_turn = turn_records[-1]
                runs.append({
                    "repeat": r_idx + 1,
                    "passed": all(t["passed"] for t in turn_records),
                    "completed": all(t["completed"] for t in turn_records),
                    "tool_expect_ok": all(t["tool_expect_ok"] for t in turn_records),
                    "abstained": final_turn["abstained"],
                    "expect_abstention": final_turn["expect_abstention"],
                    "failure_reasons": run_reasons,
                    "tool_signature": run_sigs,
                    "normalized_texts": run_texts,
                    "turns": turn_records,
                })

            sigs = [json.dumps(r["tool_signature"]) for r in runs]
            texts = [json.dumps(r["normalized_texts"]) for r in runs]
            case_results.append({
                "id": item["id"],
                "category": item.get("category", "general"),
                "turn_mode": mode,
                "passed_all_repeats": all(r["passed"] for r in runs),
                "all_completed": all(r["completed"] for r in runs),
                "tool_expect_ok": all(r["tool_expect_ok"] for r in runs),
                "tool_seq_consistent": len(set(sigs)) == 1,
                "text_consistent": len(set(texts)) == 1,
                "runs": runs,
            })

    return summarize_suite(
        service=service,
        model=model,
        repeats=repeats,
        seed=seed,
        turn_mode=turn_mode,
        case_results=case_results,
        all_latencies=all_latencies,
        all_call_counts=all_call_counts,
        peak_combined_rss_mb=peak_rss_mb,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Tier 2 live evaluation & benchmark runner for is_live / is_archive."
    )
    ap.add_argument("--service", choices=VALID_SERVICES, required=True)
    ap.add_argument(
        "-m",
        "--model",
        default="qwen3.8-27b-fp16",
        help="CERN AI Gateway model (e.g. qwen3.8-27b-fp16, gpt-oss-20b)",
    )
    ap.add_argument("-n", "--repeats", type=int, default=3, help="Repeats per case (default: 3)")
    ap.add_argument("--seed", type=int, default=0, help="Gateway random seed (default: 0)")
    ap.add_argument(
        "--turn-mode",
        choices=VALID_TURN_MODES,
        default="both",
        help="Which dataset split to execute (default: both)",
    )
    ap.add_argument("-w", "--webis", help="Webis URL (is_live only)")
    ap.add_argument("--dataset", type=pathlib.Path, help="Optional custom YAML dataset override")
    ap.add_argument(
        "--output-dir",
        type=pathlib.Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory for JSON + Markdown reports (default: {DEFAULT_OUTPUT_DIR})",
    )
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    report = asyncio.run(
        run_live_suite(
            service=args.service,
            model=args.model,
            repeats=args.repeats,
            seed=args.seed,
            turn_mode=args.turn_mode,
            webis_url=args.webis,
            dataset_path=args.dataset,
        )
    )
    print(json.dumps(report["summary"], indent=2))
    json_path, md_path = write_reports(report, output_dir=args.output_dir)
    print(f"Saved JSON report to {json_path}")
    print(f"Saved Markdown report to {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
