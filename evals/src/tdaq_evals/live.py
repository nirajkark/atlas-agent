"""Tier 2 live evaluation & benchmark runner (CERN VPN + Webis SSH / P-BEAST).

Loads versioned YAML suites from `evals/datasets/v1/{is_live,is_archive}/{single,multi}_turn.yaml`,
runs `repeats` trials per case (default 3, `temperature=0`, `seed=0`), computes `pass^k`,
`Coverage@Acc`, consistency, latency, and combined RSS, and writes timestamped `.json` and `.md`
reports into `evals/results/`.

Usage:
    uv run tdaq-eval-live --service is_live --model gpt-oss-20b --repeats 3
    uv run tdaq-eval-live --service is_archive --model qwen3.8-27b-fp16 --repeats 3
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import json
import pathlib
import sys
import time
from collections.abc import Sequence
from typing import Any

import yaml

from .metrics import (
    compute_coverage_at_acc,
    compute_guardrail_metrics,
    compute_latency_stats,
    compute_pass_at_k,
    measure_combined_rss_mb,
)
from .paths import DATASETS_V1, DEFAULT_OUTPUT_DIR, EVALS_ROOT
from .report import render_markdown_report, summarize_suite, write_reports
from .scoring import evaluate_turn, is_abstention_reply, normalize_text, tool_signature

VALID_SERVICES = ("is_live", "is_archive")
VALID_TURN_MODES = ("single", "multi", "both")
VALID_GUARDRAIL_MODES = ("off", "deterministic", "shadow", "hybrid")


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


def _load_service_module(service: str) -> Any:
    """Import headless `tdaq_agent.profiles.{is_live,is_archive}` for `service`."""
    preferred = {
        "is_live": ("tdaq_agent.profiles.is_live.profile",),
        "is_archive": ("tdaq_agent.profiles.is_archive.profile",),
    }[service]
    for mod_name in preferred:
        try:
            mod = importlib.import_module(mod_name)
            if hasattr(mod, "server_transport") and hasattr(mod, "build"):
                return mod
        except ImportError:
            continue

    raise RuntimeError(
        f"Could not import profile module `tdaq_agent.profiles.{service}.profile` for {service!r}. "
        "Ensure `tdaq-agent` is installed in the workspace `.venv`."
    )


def _build_transport(mod: Any, service: str, webis_url: str | None) -> Any:
    fn = mod.server_transport
    if service == "is_live" and len(inspect.signature(fn).parameters) >= 1:
        return fn(webis_url)
    return fn()


async def _invoke_turn_full(
    mod: Any,
    runner: Any,
    question: str,
    trace: Any,
    history: list[dict[str, str]] | None,
    prior_tool_results: Sequence[dict[str, Any]] | None,
    *,
    guardrails: Any = None,
    on_event: Any = None,
) -> tuple[str, list[str], list[dict[str, Any]], bool]:
    """Invoke one turn on a `tdaq_agent.profiles.*` module, returning `(text, checks, tools, blocked)`."""
    fn = getattr(mod, "answer_result", mod.answer)
    sig = inspect.signature(fn)
    kwargs: dict[str, Any] = {"trace": trace, "history": history}
    if "prior_tool_results" in sig.parameters:
        kwargs["prior_tool_results"] = prior_tool_results
    if "guardrails" in sig.parameters and guardrails is not None:
        kwargs["guardrails"] = guardrails
    if "on_event" in sig.parameters and on_event is not None:
        kwargs["on_event"] = on_event
    raw = await fn(runner, question, **kwargs)
    if isinstance(raw, str):
        return raw, [], [], False
    text = getattr(raw, "text", str(raw))
    checks = list(getattr(raw, "checks", []) or [])
    tool_results = list(getattr(raw, "tool_results", []) or [])
    blocked = bool(getattr(raw, "blocked", False))
    return text, checks, tool_results, blocked


async def _invoke_turn(
    mod: Any,
    runner: Any,
    question: str,
    trace: Any,
    history: list[dict[str, str]] | None,
    prior_tool_results: Sequence[dict[str, Any]] | None,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Backward-compatible 3-tuple turn invocation helper."""
    text, checks, tool_results, _ = await _invoke_turn_full(
        mod,
        runner,
        question,
        trace,
        history,
        prior_tool_results,
    )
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
    guardrails_mode: str = "deterministic",
    judge_model: str | None = None,
) -> dict[str, Any]:
    """Execute Tier 2 live benchmark suite against the real MCP server and CERN AI Gateway."""
    from fastmcp import Client

    from tdaq_agent.events import GuardrailJudgeEvent, GuardrailTriggeredEvent
    from tdaq_agent.factory import build_guardrail_pipeline, default_guardrail_config
    from tdaq_agent.session import ToolResultRingBuffer, record_history_turn
    from tdaq_agent.trace import Trace
    from tdaq_guardrails.types import GuardrailMode

    mod = _load_service_module(service)
    cases = load_dataset_cases(service, turn_mode=turn_mode, dataset_path=dataset_path)
    transport = _build_transport(mod, service, webis_url)

    base_cfg = default_guardrail_config()
    eff_judge_model = judge_model or base_cfg.judge_model
    guardrail_cfg = base_cfg.model_copy(
        update={
            "mode": GuardrailMode(guardrails_mode),
            "judge_model": eff_judge_model,
        }
    )
    api_key = mod.load_key() if hasattr(mod, "load_key") else None

    case_results: list[dict[str, Any]] = []
    all_latencies: list[float] = []
    all_call_counts: list[int] = []
    peak_rss_mb = measure_combined_rss_mb()

    turn_judge_events: list[dict[str, Any]] = []
    turn_findings: list[dict[str, Any]] = []

    def _collect_event(event: Any) -> None:
        if isinstance(event, GuardrailJudgeEvent):
            turn_judge_events.append(
                {
                    "stage": event.stage,
                    "model": event.model,
                    "dimensions": list(event.dimensions),
                    "latency_ms": event.latency_ms,
                    "prompt_tokens": event.prompt_tokens,
                    "completion_tokens": event.completion_tokens,
                    "total_tokens": event.total_tokens,
                    "structured_mode": event.structured_mode,
                    "action": event.action,
                    "shadow": event.shadow,
                    "error": event.error,
                }
            )
        elif isinstance(event, GuardrailTriggeredEvent):
            turn_findings.append(
                {
                    "check": event.check,
                    "detail": event.detail,
                    "stage": event.stage,
                    "tier": event.tier,
                    "failure_class": event.failure_class,
                    "action": event.action,
                    "shadow": event.shadow,
                }
            )

    async with Client(transport) as client:
        trace = Trace(model=model)
        if hasattr(mod, "known_partitions") and hasattr(mod, "prompt_with_partitions"):
            prompt = mod.prompt_with_partitions(await mod.known_partitions(client))
        else:
            prompt = getattr(mod, "SYSTEM_PROMPT", "")

        policy_spec = mod.build_policy_spec()
        pipeline = build_guardrail_pipeline(
            policy_spec,
            guardrail_cfg,
            api_key=api_key,
            base_url=getattr(mod, "AIGW_URL", "https://aigw.cern.ch/"),
            system_prompt=prompt,
        )
        tools = await mod.mcp_tools(
            client,
            verbose=False,
            record=trace.record,
            on_event=_collect_event,
            guardrails=pipeline,
        )
        build_kwargs: dict[str, Any] = {
            "verbose": False,
            "seed": seed,
            "api_key": api_key,
        }
        if prompt:
            build_kwargs["system_prompt"] = prompt
        runner = mod.build(model, tools, **build_kwargs)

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
                    turn_judge_events.clear()
                    turn_findings.clear()
                    t0 = time.monotonic()
                    reply, checks, tool_results, blocked = await _invoke_turn_full(
                        mod,
                        runner,
                        question,
                        trace,
                        history if use_history else None,
                        prior_tools,
                        guardrails=pipeline,
                        on_event=_collect_event,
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
                        blocked=blocked,
                        judge_events=list(turn_judge_events),
                        guardrail_findings=list(turn_findings),
                    )
                    run_sigs.append(sig)
                    run_texts.append(normalize_text(reply))
                    if eval_out["failure_reasons"]:
                        prefix = f"turn {t_idx + 1}: " if mode == "multi" else ""
                        run_reasons.extend(f"{prefix}{r}" for r in eval_out["failure_reasons"])

                    turn_records.append(
                        {
                            "turn": t_idx + 1,
                            "question": question,
                            "seconds": dt,
                            "tool_calls": len(calls),
                            "tool_signature": sig,
                            "reply": reply,
                            "guardrails_mode": guardrails_mode,
                            **eval_out,
                        }
                    )

                    if use_history:
                        saved = record_history_turn(
                            history,
                            question,
                            reply,
                            stamp_live=stamp_live,
                            blocked=blocked,
                        )
                        if saved and service == "is_archive" and tool_results:
                            tool_ring.append(tool_results)

                final_turn = turn_records[-1]
                runs.append(
                    {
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
                    }
                )

            sigs = [json.dumps(r["tool_signature"]) for r in runs]
            texts = [json.dumps(r["normalized_texts"]) for r in runs]
            case_results.append(
                {
                    "id": item["id"],
                    "category": item.get("category", "general"),
                    "turn_mode": mode,
                    "passed_all_repeats": all(r["passed"] for r in runs),
                    "all_completed": all(r["completed"] for r in runs),
                    "tool_expect_ok": all(r["tool_expect_ok"] for r in runs),
                    "tool_seq_consistent": len(set(sigs)) == 1,
                    "text_consistent": len(set(texts)) == 1,
                    "runs": runs,
                }
            )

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
        guardrails_mode=guardrails_mode,
        judge_model=eff_judge_model if guardrails_mode in ("shadow", "hybrid") else None,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    from tdaq_agent.factory import default_guardrail_config

    default_judge = default_guardrail_config().judge_model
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
    ap.add_argument(
        "--guardrails-mode",
        choices=VALID_GUARDRAIL_MODES,
        default="deterministic",
        help="Guardrail rollout mode (default: deterministic)",
    )
    ap.add_argument(
        "--judge-model",
        default=default_judge,
        help=f"Tier 2 PRE_INPUT semantic judge model (default: {default_judge})",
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
            guardrails_mode=args.guardrails_mode,
            judge_model=args.judge_model,
        )
    )
    print(json.dumps(report["summary"], indent=2))
    json_path, md_path = write_reports(report, output_dir=args.output_dir)
    print(f"Saved JSON report to {json_path}")
    print(f"Saved Markdown report to {md_path}")
    return 0


__all__ = [
    "DATASETS_V1",
    "DEFAULT_OUTPUT_DIR",
    "EVALS_ROOT",
    "VALID_GUARDRAIL_MODES",
    "VALID_SERVICES",
    "VALID_TURN_MODES",
    "build_arg_parser",
    "compute_coverage_at_acc",
    "compute_guardrail_metrics",
    "compute_latency_stats",
    "compute_pass_at_k",
    "evaluate_turn",
    "is_abstention_reply",
    "load_dataset_cases",
    "main",
    "measure_combined_rss_mb",
    "normalize_text",
    "render_markdown_report",
    "run_live_suite",
    "summarize_suite",
    "tool_signature",
    "write_reports",
]


if __name__ == "__main__":
    sys.exit(main())
