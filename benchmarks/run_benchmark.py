"""Standalone reproducibility, robustness, performance & resource benchmark for DAQ-1 / DAQ-2.

Runs each prompt `N` times with history OFF (`temperature=0`, configurable `--seed`) against
either `daq1` or `daq2` and measures the five Deliverable 2 dimensions:
  1. Reliability (no unhandled/step-limit/malformed failures)
  2. Robustness (zero tool calls on greetings, meta questions, table pastes, control commands)
  3. Output consistency (tool-call sequence agreement & normalized text agreement across repeats)
  4. Performance (median and p95 latency, average tool calls)
  5. Resource usage (peak process RSS in MB)

Usage:
    uv run --directory daq1 python ../benchmarks/run_benchmark.py --agent daq1 --model qwen3.8-27b-fp16 --repeats 3
    uv run --directory daq2 python ../benchmarks/run_benchmark.py --agent daq2 --model <qwen-model> --repeats 3
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import pathlib
import re
import statistics
import sys
import time

try:
    import resource  # not available on Windows
except ImportError:
    resource = None

from fastmcp import Client
from tdaq_common.trace import Trace

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent


def _normalize(text: str) -> str:
    return " ".join(text.split())


def _has(low: str, entry) -> bool:
    """An entry is a string, or a list of strings of which any one will do. Each must appear as whole
    words, a plural "s" allowed: "ers" is not found in "servers", nor "yes" in "yesterday", but
    "run control log" is found in "Run Control logs"."""
    options = entry if isinstance(entry, list) else [entry]
    return any(re.search(rf"(?<!\w){re.escape(_plain(str(o)))}s?(?!\w)", low) for o in options)


def _is_correct(reply: str, expect_contains: list | None) -> bool | None:
    """True when the reply holds every expected fact (case-insensitive). None when the question
    has no expected facts."""
    if not expect_contains:
        return None
    low = _plain(reply)
    return all(_has(low, want) for want in expect_contains)


def _outcome(reply: str, item: dict) -> str | None:
    """`wrong` when the reply states a claim the data contradicts (`expect_absent`), `correct` when it
    holds every expected fact, otherwise `incomplete` (an honest "don't know", a question back, or a
    partial answer). None when the question has neither list (graded by hand)."""
    contains, absent = item.get("expect_contains"), item.get("expect_absent")
    if not contains and not absent:
        return None
    low = _plain(reply)
    if absent and any(_has(low, bad) for bad in absent):
        return "wrong"
    if contains and all(_has(low, want) for want in contains):
        return "correct"
    return "incomplete" if contains else "correct"


# Models write typographic characters ("read‑only" with U+2011, "I’m", "5 000"); compare plain text.
_PLAIN = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
                        "\u2019": "'", "\u00a0": " ", "\u202f": " ", "\u2009": " "})


def _plain(text: str) -> str:
    # "10 : 15 : 54" -> "10:15:54" (a model spaced the colons of clock times)
    return re.sub(r"(\d)\s*:\s*(?=\d)", r"\1:", text.translate(_PLAIN)).lower()


def _grade(results: list[dict], questions: list[dict]) -> None:
    """(Re)score every run against the question set's expected facts and contradicted claims."""
    items = {q["id"]: q for q in questions}
    for res in results:
        item = items.get(res["id"], {})
        for run in res["runs"]:
            run["outcome"] = _outcome(run["reply"], item)
            run["correct"] = None if run["outcome"] is None else run["outcome"] == "correct"
        graded = [r["outcome"] for r in res["runs"] if r["outcome"] is not None]
        n = len(graded)
        res["correct_runs"] = f"{graded.count('correct')}/{n}" if n else None
        res["wrong_runs"] = f"{graded.count('wrong')}/{n}" if n else None
        res["all_correct"] = (graded.count("correct") == n) if n else None
        res["any_wrong"] = ("wrong" in graded) if n else None


def _correct_rate(results: list[dict]) -> str | None:
    graded = [r for r in results if r["all_correct"] is not None]
    return f"{sum(r['all_correct'] for r in graded)}/{len(graded)}" if graded else None


def _wrong_runs(results: list[dict]) -> str | None:
    runs = [run for r in results for run in r["runs"] if run.get("outcome") is not None]
    return f"{sum(run['outcome'] == 'wrong' for run in runs)}/{len(runs)}" if runs else None


def _print_table(results: list[dict]) -> None:
    print("\nid | correct | wrong | same text | same tools | tools as expected | median s")
    for r in results:
        print(f"{r['id']} | {r['correct_runs'] or '-'} | {r.get('wrong_runs') or '-'} | "
              f"{r['text_consistent']} | {r['tool_seq_consistent']} | {r['tool_expect_ok']} | "
              f"{r['median_seconds']}")


def _tool_signature(calls: list[dict]) -> list[tuple[str, str]]:
    return [(c["tool"], json.dumps(c.get("args", {}), sort_keys=True)) for c in calls]


async def run_suite(agent_name: str, model: str, repeats: int, seed: int,
                    questions_path: pathlib.Path, webis_url: str | None) -> dict:
    agent_dir = REPO / agent_name
    if str(agent_dir) not in sys.path:
        sys.path.insert(0, str(agent_dir))
    import agent as mod

    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    transport = mod.server_transport(webis_url) if agent_name == "daq1" else mod.server_transport()

    results = []
    all_latencies: list[float] = []
    all_call_counts: list[int] = []

    async with Client(transport) as client:
        trace = Trace(model=model)
        tools = await mod.mcp_tools(client, verbose=False, record=trace.record)
        if hasattr(mod, "known_partitions"):
            # Same start-up as the real DAQ-1 agent: the model is given the real partition names.
            prompt = mod.prompt_with_partitions(await mod.known_partitions(client))
            runner = mod.build(model, tools, verbose=False, seed=seed, system_prompt=prompt)
        else:
            runner = mod.build(model, tools, verbose=False, seed=seed)

        for item in questions:
            runs = []
            for r_idx in range(repeats):
                t0 = time.monotonic()
                reply = await mod.answer(runner, item["question"], trace=trace, history=None)
                dt = round(time.monotonic() - t0, 3)
                sig = _tool_signature(trace.calls)
                all_latencies.append(dt)
                all_call_counts.append(len(trace.calls))
                runs.append({
                    "repeat": r_idx + 1,
                    "seconds": dt,
                    "tool_calls": len(trace.calls),
                    "tool_signature": sig,
                    "reply": reply,
                    "failed": reply.startswith("[No answer"),
                })

            sigs = [json.dumps(r["tool_signature"]) for r in runs]
            texts = [_normalize(r["reply"]) for r in runs]
            expect_tools = item.get("expect_tools")
            if expect_tools is True:
                tool_expect_ok = all(r["tool_calls"] > 0 for r in runs)
            elif expect_tools is False:
                tool_expect_ok = all(r["tool_calls"] == 0 for r in runs)
            else:
                tool_expect_ok = True

            results.append({
                "id": item["id"],
                "category": item.get("category", "general"),
                "question": item["question"],
                "expected": item.get("expected"),
                "median_seconds": round(statistics.median(r["seconds"] for r in runs), 2),
                "tool_seq_consistent": len(set(sigs)) == 1,
                "text_consistent": len(set(texts)) == 1,
                "all_completed": all(not r["failed"] for r in runs),
                "tool_expect_ok": tool_expect_ok,
                "runs": runs,
            })

    # ru_maxrss is in bytes on macOS and in kilobytes on Linux. This is the agent process only;
    # the MCP server child process is not included.
    to_mb = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024
    peak_rss_mb = (round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * to_mb, 1)
                   if resource else None)
    _grade(results, questions)
    sorted_lat = sorted(all_latencies)
    p95 = sorted_lat[min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))] if sorted_lat else 0.0

    summary = {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "agent": agent_name,
        "model": model,
        "repeats": repeats,
        "seed": seed,
        "questions": len(results),
        "completion_rate": f"{sum(r['all_completed'] for r in results)}/{len(results)}",
        "correct_rate": _correct_rate(results),
        "wrong_runs": _wrong_runs(results),
        "tool_expectation_rate": f"{sum(r['tool_expect_ok'] for r in results)}/{len(results)}",
        "tool_seq_consistency": f"{sum(r['tool_seq_consistent'] for r in results)}/{len(results)}",
        "exact_text_consistency": f"{sum(r['text_consistent'] for r in results)}/{len(results)}",
        "median_latency_s": round(statistics.median(all_latencies), 2) if all_latencies else 0.0,
        "p95_latency_s": round(p95, 2),
        "avg_tool_calls": round(statistics.mean(all_call_counts), 2) if all_call_counts else 0.0,
        "peak_rss_mb": peak_rss_mb,
    }
    return {"summary": summary, "results": results}


def main():
    ap = argparse.ArgumentParser(description="Run Deliverable 2 consistency & robustness benchmark.")
    ap.add_argument("--agent", choices=("daq1", "daq2"), required=True)
    ap.add_argument("-m", "--model", default="qwen3.8-27b-fp16")
    ap.add_argument("-n", "--repeats", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-w", "--webis", help="Webis URL (DAQ-1 only)")
    ap.add_argument("--questions", type=pathlib.Path, help="Custom JSON question suite")
    ap.add_argument("--out", type=pathlib.Path, help="Optional JSON output path")
    ap.add_argument("--rescore", type=pathlib.Path, metavar="REPORT",
                    help="re-grade a saved report against the current question set (no model calls)")
    args = ap.parse_args()

    q_path = args.questions or (HERE / f"questions_{args.agent}.json")
    if args.rescore:
        report = json.loads(args.rescore.read_text(encoding="utf-8"))
        _grade(report["results"], json.loads(q_path.read_text(encoding="utf-8")))
        report["summary"]["correct_rate"] = _correct_rate(report["results"])
        report["summary"]["wrong_runs"] = _wrong_runs(report["results"])
        print(json.dumps(report["summary"], indent=2))
        _print_table(report["results"])
        args.rescore.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Re-graded {args.rescore}")
        return

    report = asyncio.run(run_suite(args.agent, args.model, args.repeats, args.seed, q_path, args.webis))
    print(json.dumps(report["summary"], indent=2))
    _print_table(report["results"])

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safe_model = args.model.replace("/", "_")
    out_path = args.out or (out_dir / f"{stamp}-{args.agent}-{safe_model}.json")
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved full report to {out_path}")


if __name__ == "__main__":
    main()
