"""Paired Stage 4 comparison runner: Setup A (single) vs B (router) vs C (multi-agent).

Runs the chosen setups over the exact same questions, replay fixtures, model, and step limit
(research-plan.md Stage 4 / RQ2), saving per-question JSONL under bench/results/raw/ and
printing a side-by-side comparison table.

Usage:
    PBEAST_REPLAY=../daq2/bench/fixtures uv run python -m bench.compare
    uv run python -m bench.compare --setups single,router,multi --repeats 2 -m gpt-oss-20b
    uv run python -m bench.compare --rescore bench/results/raw/compare-*.jsonl
"""

import argparse
import asyncio
import json
import math
import os
import pathlib
import subprocess
import time

from fastmcp import Client
from tdaq_common import bridge
from tdaq_common.trace import Trace

import routing
import setups
from bench import run_routing, score
from transport import server_transport

RAW = pathlib.Path(__file__).parent / "results" / "raw"


def git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=pathlib.Path(__file__).resolve().parent,
            stderr=subprocess.DEVNULL, text=True)
        return out.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    xs = sorted(values)
    idx = min(len(xs) - 1, max(0, math.ceil(p / 100.0 * len(xs)) - 1))
    return round(xs[idx], 3)


def paired_diff(rows: list[dict], baseline: str = "single") -> dict:
    """Paired right-vs-not-right breakdown comparing each setup against `baseline` on matched
    (repeat, id) pairs (the exact 2x2 table needed for McNemar's test in Stage 5)."""
    by_setup: dict[str, dict[tuple, bool]] = {}
    for r in rows:
        key = (r.get("repeat", 1), r["id"])
        by_setup.setdefault(r["setup"], {})[key] = (r.get("score") == "right")
    if baseline not in by_setup:
        return {}
    base = by_setup[baseline]
    out = {}
    for name, cur in by_setup.items():
        if name == baseline:
            continue
        common = sorted(set(base) & set(cur))
        both_right = sum(base[k] and cur[k] for k in common)
        both_wrong = sum((not base[k]) and (not cur[k]) for k in common)
        only_cur = sum((not base[k]) and cur[k] for k in common)
        only_base = sum(base[k] and (not cur[k]) for k in common)
        out[f"{name}_vs_{baseline}"] = {
            "pairs": len(common),
            "both_right": both_right,
            "both_not_right": both_wrong,
            "only_challenger_right": only_cur,
            "only_baseline_right": only_base,
            "net_gain": only_cur - only_base,
        }
    return out


def summarize_comparison(rows: list[dict]) -> dict:
    """Aggregate per-setup routing metrics, latency percentiles, tool usage, and paired diffs."""
    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r["setup"], []).append(r)

    per_setup = {}
    for name, rs in grouped.items():
        n = len(rs)
        secs = [float(r.get("seconds", 0.0)) for r in rs]
        calls = [int(r.get("n_calls", len(r.get("calls", [])))) for r in rs]
        bound = [int(r.get("bound_tools", 0)) for r in rs]
        per_setup[name] = {
            **score.summary(rs),
            "mean_calls": round(sum(calls) / n, 2) if n else 0.0,
            "mean_bound_tools": round(sum(bound) / n, 1) if n else 0.0,
            "mean_seconds": round(sum(secs) / n, 3) if n else 0.0,
            "p50_seconds": _percentile(secs, 50),
            "p95_seconds": _percentile(secs, 95),
            "grounding_flagged": sum(bool(r.get("grounding_flagged")) for r in rs),
            "noted": sum(bool(r.get("noted")) for r in rs),
        }
    return {"setups": per_setup, "paired": paired_diff(rows)}


def format_table(summary: dict) -> str:
    """Compact markdown/terminal summary table across setups."""
    lines = [
        "| Setup | n | Right / Extra / Wrong | Pydantic Strict | DeepEval | Mean Tools | Bound | p50 s | p95 s | Grounding Flags |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in summary.get("setups", {}).items():
        all_ = s.get("all", {})
        c = all_.get("counts", {})
        rew = f"{c.get('right', 0)} / {c.get('extra', 0)} / {c.get('wrong', 0)}"
        lines.append(
            f"| {name} | {all_.get('n', 0)} | {rew} | {all_.get('pydantic_strict', 0):.2f} | "
            f"{all_.get('deepeval_mean', 0):.2f} | {s.get('mean_calls', 0):.2f} | "
            f"{s.get('mean_bound_tools', 0):.1f} | {s.get('p50_seconds', 0):.2f} | "
            f"{s.get('p95_seconds', 0):.2f} | {s.get('grounding_flagged', 0)} |"
        )
    paired = summary.get("paired") or {}
    if paired:
        lines.append("")
        lines.append("Paired vs baseline (`single`):")
        for label, d in paired.items():
            lines.append(
                f"- {label}: pairs={d['pairs']}, only_challenger_right={d['only_challenger_right']}, "
                f"only_baseline_right={d['only_baseline_right']}, net_gain={d['net_gain']:+d}"
            )
    return "\n".join(lines)


async def run_comparison(runners: dict, questions: list[dict], model: str,
                         repeats: int = 1, meaning: str = "on",
                         out_path: pathlib.Path | None = None,
                         trace: Trace | None = None) -> list[dict]:
    """Run each runner in `runners` over `questions` for `repeats` rounds and return all rows."""
    sha = git_sha()
    rows: list[dict] = []
    for rep in range(1, repeats + 1):
        for setup_name, runner in runners.items():
            for q in questions:
                t0 = time.monotonic()
                text = await runner.answer(q["q"], trace=trace)
                elapsed = round(time.monotonic() - t0, 3)
                info = getattr(runner, "last_info", None)
                raw_calls = (info.calls if info is not None
                             else list(trace.calls) if trace is not None else [])
                calls = [c["tool"] if isinstance(c, dict) else str(c) for c in raw_calls]
                sides = routing.sides_used(calls)
                checks_fired = list(info.checks) if info is not None else []
                row = {
                    "setup": setup_name,
                    "repeat": rep,
                    "model": model,
                    "meaning": meaning,
                    "git_sha": sha,
                    **q,
                    "sides": sorted(sides),
                    "score": score.score(q["route"], sides),
                    "noted": run_routing.has_route_note(text),
                    "grounding_flagged": "ungrounded" in checks_fired,
                    "checks": checks_fired,
                    "calls": calls,
                    "n_calls": len(calls),
                    "bound_tools": info.bound_tools if info is not None else 0,
                    "seconds": elapsed,
                    "answer": text,
                }
                rows.append(row)
                if out_path is not None:
                    with out_path.open("a") as f:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"[r{rep} {setup_name:6}] {q['id']} {q['route']:4} "
                      f"read {'+'.join(row['sides']) or '-':8} {row['score']:5} ({elapsed:.2f}s)")
    return rows


async def main():
    ap = argparse.ArgumentParser(description="Compare Stage 4 setups A (single), B (router), C (multi).")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("--setups", default="single,router,multi",
                    help="comma-separated setups (single, router, multi or A, B, C)")
    ap.add_argument("--only", help="comma-separated question ids")
    ap.add_argument("--repeats", type=int, default=1, help="number of paired repeats")
    ap.add_argument("--rescore", nargs="+", help="rescore existing compare-*.jsonl file(s) and exit")
    args = ap.parse_args()

    if args.rescore:
        for path in args.rescore:
            rows = [json.loads(line) for line in open(path)]
            summary = summarize_comparison(rows)
            print(path)
            print(format_table(summary))
        return

    chosen = [setups.normalize_setup(s) for s in args.setups.split(",") if s.strip()]
    qs = score.questions()
    if args.only:
        keep = set(args.only.split(","))
        qs = [q for q in qs if q["id"] in keep]

    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"compare-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    meaning_env = os.environ.get("TDAQ_MEANING", "on")
    trace = Trace(path=os.environ.get("TDAQ_TRACE") or "", model=args.model)

    async with Client(server_transport()) as client:
        tools = await bridge.mcp_tools(client, False, trace.record)
        runners = {name: setups.build_runner(name, args.model, tools) for name in chosen}
        rows = await run_comparison(
            runners, qs, model=args.model, repeats=args.repeats,
            meaning=meaning_env, out_path=out, trace=trace)

    summary = summarize_comparison(rows)
    print("\n" + format_table(summary))
    print(f"\nraw: {out}")


if __name__ == "__main__":
    asyncio.run(main())
