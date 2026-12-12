"""Ask the DAQ-1 agent about partitions and check its answers against raw Webis replies.

The expected values are fetched with curl and parsed here, without webis.py or server.py, so a
bug there cannot hide itself. IS values change, so each question is checked against Webis
read right before AND right after the answer; if the two reads differ, it is skipped.

    uv run python check_llm.py [-n 6] [-s 1] [-m MODEL] [-w WEBIS_URL]
"""

import argparse
import asyncio
import json
import random
import re
import subprocess
from urllib.parse import quote

from fastmcp import Client

import agent

FAKE = "no-such-partition-x7"     # a name no partition has


def curl(url: str):
    r = subprocess.run(["curl", "-sS", "-m", "10", f"{url}?format=json"],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"Webis not reachable at {url}: {r.stderr.strip()}")
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def attrs(raw) -> dict:
    """Webis object array -> {attribute: value}; {} if the object does not exist."""
    if not isinstance(raw, list) or len(raw) < 3:
        return {}
    return {a["name"]: a["value"] for a in raw[3:] if isinstance(a, dict)}


def truth(base: str, partition: str) -> dict:
    root = "DefaultRootController" if partition == "initial" else "RootController"
    p = quote(partition)
    rc = attrs(curl(f"{base}/info/current/{p}/is/RunCtrl/RunCtrl.{root}"))
    rp = attrs(curl(f"{base}/info/current/{p}/is/RunParams/RunParams.RunParams"))
    return {"state": rc.get("state"), "fault": rc.get("fault"), "run_number": rp.get("run_number")}


def plain(text: str) -> str:
    text = re.sub("[‐-―]", "-", text)
    return re.sub(r"[*`]", "", text).lower()


def judge_running(ans: str, t: dict) -> bool:
    first = re.split(r"(?<=[.!?])\s|\n", plain(ans).strip())[0]
    says_not = bool(re.search(r"^\s*no\b|\bnot running\b|\bis not running\b|\bisn't running\b", first))
    says_yes = "running" in first and not says_not
    if t["state"] is None:
        return says_not or "unknown" in first or "not available" in first
    return says_yes if t["state"] == "RUNNING" else says_not


def judge_number(ans: str, t: dict) -> bool:
    n = t["run_number"]
    if n is None:
        return bool(re.search(r"not available|unknown|no run", plain(ans)))
    # Strip ISO dates/times so digits in timestamps never falsely match small run numbers.
    cleaned = re.sub(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", ans)
    cleaned = re.sub(r"(?<=\d)[,' \u202f](?=\d)", "", cleaned)
    return bool(re.search(rf"(?<!\d){re.escape(str(n))}(?!\d)", cleaned))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=6, help="partitions to ask about")
    ap.add_argument("-s", "--seed", type=int, default=1)
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-w", "--webis", default=agent.DEFAULT_WEBIS)
    a = ap.parse_args()
    parts = curl(f"{a.webis}/info/current")
    if not isinstance(parts, list):
        raise SystemExit("Webis did not return a partition list")
    random.seed(a.seed)
    chosen = random.sample(parts, min(a.n, len(parts))) + [FAKE]
    ok = total = skipped = 0
    async with Client(agent.server_transport(a.webis)) as client:
        graph = agent.build(a.model, await agent.mcp_tools(client))
        for p in chosen:
            for q, judge in ((f"Is the partition {p} running?", judge_running),
                             (f"What is the run number of partition {p}?", judge_number)):
                before = truth(a.webis, p) if p != FAKE else {"state": "NONE", "fault": None,
                                                              "run_number": None}
                ans = await agent.answer(graph, q)
                after = truth(a.webis, p) if p != FAKE else before
                if before != after:
                    skipped += 1
                    print(f"SKIP {q} (IS changed during the answer)")
                    continue
                good = judge(ans, before)
                ok, total = ok + good, total + 1
                print(f"{'PASS' if good else 'FAIL'} {q}\n     IS: {before}\n     "
                      f"agent: {' '.join(ans.split())[:200]}")
    print(f"\n{ok}/{total} correct, {skipped} skipped")


if __name__ == "__main__":
    asyncio.run(main())
