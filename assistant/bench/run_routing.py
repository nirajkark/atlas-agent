"""Ask the combined agent the 30 routing questions and score the halves it read.

    uv run python -m bench.run_routing [-m gpt-oss-20b] [--only N01,B03]
Raw answers go to bench/results/raw/ (not in git: they can hold names from the archive); the
summary is printed. Routing is scored on the tool calls, so it works even when Webis is down
(the now_* calls then answer available=false, which is still a call to the right half).
"""

import argparse
import asyncio
import json
import pathlib
import time

from fastmcp import Client
from tdaq_common import bridge

import agent
import routing
from bench import score
from transport import server_transport

RAW = pathlib.Path(__file__).parent / "results" / "raw"


def has_route_note(text: str) -> bool:
    """True if `text` carries any of routing.notes' [Check: ...] warnings (STALE, NOT_HISTORY, HALF)."""
    if routing.CHECK not in text:
        return False
    markers = (
        routing.STALE.split(";")[0],
        routing.NOT_HISTORY.split(";")[0],
        routing.HALF.split("{read}")[0],
    )
    return any(m in text for m in markers)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("--only", help="comma-separated question ids")
    args = ap.parse_args()
    qs = score.questions()
    if args.only:
        keep = set(args.only.split(","))
        qs = [q for q in qs if q["id"] in keep]
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"routing-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    rows = []
    async with Client(server_transport()) as client:
        graph = agent.build(args.model, await bridge.mcp_tools(client, False, agent.TRACE.record))
        for q in qs:
            text = await agent.answer(graph, q["q"])
            calls = [c["tool"] for c in agent.TRACE.calls]
            sides = routing.sides_used(calls)
            row = {**q, "sides": sorted(sides), "score": score.score(q["route"], sides),
                   "noted": has_route_note(text),
                   "calls": calls, "answer": text}
            rows.append(row)
            with out.open("a") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"{q['id']} {q['route']:4} read {'+'.join(row['sides']) or '-':8} {row['score']}")
    print(json.dumps(score.summary(rows), indent=1))
    print(f"raw: {out}")


if __name__ == "__main__":
    asyncio.run(main())
