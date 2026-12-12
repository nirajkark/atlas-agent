"""Ask the test questions through the DAQ-2 agent against recorded fixtures, and score them.

    uv run python bench/run.py [--split dev|heldout|fresh|all] [-m MODEL] [-k REPEATS] [--only CAT]

TDAQ_MEANING=off runs without the meaning layer (Stage 2 tools and prompt); the file names then
end in -meaning-off.

P-BEAST is replaced by the fixtures (PBEAST_REPLAY), so runs need no VPN for data and repeat
the same archive replies. The LLM runs live on the CERN AI Gateway. Writes
bench/results/<time>-<model>-<split>.md (summary) and bench/results/raw/<same>.jsonl.
"""

import argparse
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime


def _git_sha() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                           cwd=pathlib.Path(__file__).resolve().parent, timeout=5)
        return r.stdout.strip() or "unknown"
    except Exception:
        return "unknown"

HERE = pathlib.Path(__file__).resolve().parent
os.environ["PBEAST_REPLAY"] = str(HERE / "fixtures")      # before the server starts
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from fastmcp import Client  # noqa: E402

import agent  # noqa: E402
from judge import verdict  # noqa: E402

TIMEOUT = 240
GATEWAY_FAILURES = 3          # in a row: the run is stopped, not scored


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "heldout", "fresh", "all"])
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-k", "--repeats", type=int, default=1)
    ap.add_argument("--only", help="only this category")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--rejudge", help="re-score the answers of a raw .jsonl with the current "
                    "test set and judge, without asking the model again")
    a = ap.parse_args()
    if a.rejudge:
        return rejudge(pathlib.Path(a.rejudge), a)
    qs = json.loads((HERE / "testset.json").read_text())
    qs = [q for q in qs if a.split == "all" or q["split"] == a.split]
    if a.only:
        qs = [q for q in qs if q["category"] == a.only]
    qs = qs[:a.limit] if a.limit else qs
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    mode = "" if agent.meaning_on() else "-meaning-off"
    out = HERE / "results"
    (out / "raw").mkdir(parents=True, exist_ok=True)
    raw_path = out / "raw" / f"{stamp}-{a.model}-{a.split}{mode}.jsonl"
    rows = []
    sha = _git_sha()
    with raw_path.open("w") as raw:
        async with Client(agent.server_transport()) as client:
            calls = []
            graph = agent.build(a.model, await agent.mcp_tools(
                client, False, lambda n, args, d: calls.append({"tool": n, "args": args, "result": d})))
            down = 0
            for rep in range(a.repeats):
                for q in qs:
                    if down >= GATEWAY_FAILURES:
                        break
                    calls.clear()
                    t0 = time.time()
                    try:
                        ans = await asyncio.wait_for(agent.answer(graph, q["question"]), TIMEOUT)
                    except Exception as e:      # noqa: BLE001 - recorded as a failed answer
                        ans = f"[No answer: {type(e).__name__}: {str(e)[:200]}]"
                    is_gw_fail = (ans.startswith("[No answer: cannot reach")
                                  or ans.startswith("[No answer: the LLM gateway timed out")
                                  or ans.startswith("[No answer: TimeoutError"))
                    down = down + 1 if is_gw_fail else 0
                    ok, why = verdict(q, ans)
                    missing = sum("not_recorded" in json.dumps(c["result"]) for c in calls)
                    row = {"id": q["id"], "repeat": rep, "case": q["case"], "category": q["category"],
                           "question": q["question"], "expected": q["expected"], "passed": ok,
                           "judge": why, "answer": ans, "seconds": round(time.time() - t0, 1),
                           "tools": [c["tool"] for c in calls], "not_recorded": missing,
                           "git_sha": sha}
                    rows.append(row)
                    raw.write(json.dumps({**row, "calls": calls}, ensure_ascii=False, default=str) + "\n")
                    raw.flush()
                    print(f"{'PASS' if ok else 'FAIL'} {q['id']} {q['category']:12s} {row['seconds']:5.1f}s "
                          f"{q['question'][:70]}", flush=True)
    if down >= GATEWAY_FAILURES:
        print(f"ABORTED: the LLM gateway failed {down} times in a row; no summary written. "
              "Check the VPN and run again.")
        return
    write_summary(out / f"{stamp}-{a.model}-{a.split}{mode}.md", rows, a)


def rejudge(raw, a):
    tests = {q["id"]: q for q in json.loads((HERE / "testset.json").read_text())}
    rows = []
    for line in raw.read_text().splitlines():
        r = json.loads(line)
        r.pop("calls", None)
        q = tests[r["id"]]
        r["expected"] = q["expected"]
        r["passed"], r["judge"] = verdict(q, r["answer"])
        rows.append(r)
    stem = raw.stem.removesuffix("-meaning-off")
    a.model, a.split = stem.split("-", 2)[2].rsplit("-", 1)
    a.meaning = stem == raw.stem
    a.repeats = 1 + max(r["repeat"] for r in rows)
    write_summary(raw.parent.parent / f"{raw.stem}-rejudged.md", rows, a)


def write_summary(path, rows, a):
    by = defaultdict(list)
    for r in rows:
        by[r["category"]].append(r["passed"])
    total = sum(r["passed"] for r in rows)
    sha = rows[0].get("git_sha", _git_sha()) if rows else _git_sha()
    lat = sorted(r["seconds"] for r in rows)
    p50 = lat[len(lat) // 2] if lat else 0.0
    p95 = lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else 0.0
    by_id = defaultdict(list)
    for r in rows:
        by_id[r["id"]].append(r["passed"])
    k = a.repeats
    pass_lines = []
    if k > 1 and by_id:
        pass_at_k = sum(any(v) for v in by_id.values())
        pass_pow_k = sum(all(v) for v in by_id.values())
        pass_lines = [f"pass@{k}: **{pass_at_k}/{len(by_id)}** | pass^{k}: **{pass_pow_k}/{len(by_id)}**"]
    lines = [f"# Test set run: {a.model}, split {a.split}, {a.repeats} repeat(s)", "",
             f"{datetime.now():%Y-%m-%d %H:%M}; git `{sha}`; P-BEAST replayed from bench/fixtures; LLM live; "
             f"meaning layer {'on' if getattr(a, 'meaning', agent.meaning_on()) else 'OFF'}; "
             f"latency p50={p50}s p95={p95}s.", "",
             f"**{total}/{len(rows)} passed**", *pass_lines, "", "| category | passed |", "|---|---|"]
    lines += [f"| {c} | {sum(v)}/{len(v)} |" for c, v in sorted(by.items())]
    miss = sum(r["not_recorded"] for r in rows)
    flagged = [r for r in rows if "[Check: not found in the tool results" in r["answer"]]
    lines += ["", f"Tool calls outside the recorded data (not_recorded): {miss}",
              f"Answers with a value no tool returned (grounding check): {len(flagged)} "
              f"({sum(not r['passed'] for r in flagged)} of them failed)", "",
              "## Failures", ""]
    for r in rows:
        if not r["passed"]:
            ans = " ".join(r["answer"].split())[:400]
            lines += [f"**{r['id']}** ({r['category']}, {r['case']}) {r['question']}  ",
                      f"Judge: {r['judge']}. Tools: {', '.join(r['tools']) or 'none'}  ",
                      f"> {ans}", ""]
    path.write_text("\n".join(lines) + "\n")
    print(f"\n{total}/{len(rows)} passed -> {path}")


if __name__ == "__main__":
    asyncio.run(main())
