"""Ask the agent about random times and check its answers against plain curl.

The expected values are fetched and parsed here without pbeast.py/series.py/server.py, so a
bug there cannot hide itself.   uv run python check_llm.py [-n 6] [-s 1] [-m MODEL]
"""

import argparse
import asyncio
import datetime as dt
import json
import random
import re
import subprocess
from pathlib import Path
from zoneinfo import ZoneInfo

from fastmcp import Client

import agent
import catalog

HERE = Path(__file__).parent
URL = "https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api/tdaq/pbeast/readSeries"
Z = ZoneInfo("Europe/Zurich")


def curl(series: str, a: int, b: int) -> list:
    """Data points [[ms, value], ...] of one series."""
    cmd = ["curl", "-sS", "-f", "-m", "40", "--cacert", str(HERE / "certs/cern-ca.pem"), "-G", URL,
           "--data-urlencode", f"id={series}"]
    for p in ("plotType=line", f"from={a}", f"to={b}", "isRegexp=false", "readRawData=true",
              "useFQN=false", "maxDataPoints=5000", "nextInterval=0"):
        cmd += ["-d", p]
    r = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    return r[0]["datapoints"] if r else []


def at(points: list, t: int):
    """Value at t (seconds): held across two equal points, or published within 5 minutes."""
    before = [p for p in points if p[0] <= t * 1000]
    after = [p for p in points if p[0] > t * 1000]
    if not before or before[-1][1] is None:
        return None
    ms, v = before[-1]
    held = bool(after) and after[0][1] == v
    return v if held or t * 1000 - ms <= 300_000 else None


def running_seconds(points: list, a: int, b: int) -> float:
    s = 0.0
    for i, (ms, v) in enumerate(points):
        if v == "RUNNING":
            end = points[i + 1][0] if i + 1 < len(points) else ms
            s += max(0, min(end, b * 1000) - max(ms, a * 1000)) / 1000
    return s


def plain(text: str) -> str:
    """Normalise model typography so that numbers can be compared."""
    text = re.sub("[‐-―]", "-", text)
    text = re.sub("[   ]", " ", text).replace("*", "").replace("`", "")
    return re.sub(r"(?<=\d)[ ,](?=\d{3}(?!\d))", "", text)


def has_number(text: str, value: float, rel: float) -> bool:
    return any(abs(float(n) - value) <= max(rel * abs(value), 1e-9)
               for n in re.findall(r"\d+(?:\.\d+)?", plain(text)))


def check_state(text: str, state) -> bool:
    body = re.sub(r"^\s*answer:?\s*", "", plain(text).lower().strip())
    low = re.split(r"(?<=[.!?])\s|\n", body)[0]
    unknown = re.search(r"unknown|not available|no data|does not have|no archived|cannot (be )?determine|can't", low)
    neg = re.search(r"not (in the )?running|wasn't running|\bno\b", low.split("entered running")[0])
    if state is None:
        return bool(unknown)
    return bool(neg) is (state != "RUNNING") and not (unknown and state == "RUNNING")


def cases(p: str, t: int) -> list:
    """(question, checker, expected) for one instant."""
    local = dt.datetime.fromtimestamp(t, Z)
    when, day = f"{local:%H:%M}", f"{local.day} {local:%B %Y}"
    st = curl(f"{p}.RCStateInfo.state.{catalog.run_control(p)[2]}", t - 900, t + 3600)
    state = at(st, t)
    out = [(f"Was {p} running at {when} CERN time on {day}?", lambda r: check_state(r, state), state)]
    sec = running_seconds(st, t, t + 3600)
    out.append((f"How long was {p} running in the hour starting at {when} CERN time on {day}? "
                "Give seconds.",
                (lambda r: has_number(r, round(sec, 3), 0.001) or
                 (sec == 0 and check_state(r, "NONE"))) if st else
                (lambda r: check_state(r, None)), round(sec, 1) if st else "no data"))
    if state == "RUNNING":
        run = at(curl(f"{p}.LumiBlock.RunNumber.RunParams.LumiBlock", t - 900, t + 1), t)
        out.append((f"Which run was {p} in at {when} CERN time on {day}?",
                    lambda r: run is None or has_number(r, run, 0), run))
        rate = at(curl(f"{p}.HLTSV.Rate.DF.HLTSV.Events", t - 120, t + 1), t)
        out.append((f"What was the L1 rate of {p} at {when} CERN time on {day}?",
                    lambda r: rate is None or has_number(r, rate, 0.001), rate))
    return out


async def run(n: int, seed: int, model: str, partition: str):
    rnd = random.Random(seed)
    lo, hi = (int(dt.datetime(2025, m, d, tzinfo=Z).timestamp()) for m, d in ((5, 1), (11, 1)))
    good = total = 0
    lines = [f"# LLM answers checked against plain curl: {model}, {partition}, seed {seed}", ""]
    async with Client(agent.server_transport()) as c:
        graph = agent.build(model, await agent.mcp_tools(c, False))
        for _ in range(n):
            t = rnd.randrange(lo, hi) // 60 * 60
            for q, ok, want in cases(partition, t):
                reply = await agent.answer(graph, q)
                passed = ok(reply)
                good, total = good + passed, total + 1
                print("ok  " if passed else "FAIL", "|", q, "| curl:", want,
                      "" if passed else "| LLM: " + plain(reply)[:220].replace("\n", " "), flush=True)
                lines += [f"## {'ok' if passed else 'FAIL'}: {q}", "", f"curl: `{want}`", "", reply, ""]
    print(f"{good}/{total} passed")
    lines.insert(1, f"\n**{good}/{total} passed**\n")
    path = HERE / "evals" / f"{dt.datetime.now():%Y%m%d-%H%M%S}-check-{model}-{partition}.md"
    path.write_text("\n".join(lines))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=6, help="number of random times")
    ap.add_argument("-s", "--seed", type=int, default=1)
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-p", "--partition", default="ATLAS")
    a = ap.parse_args()
    asyncio.run(run(a.n, a.seed, a.model, a.partition))
