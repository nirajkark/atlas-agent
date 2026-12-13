"""Questions about NOW, with answer keys computed by code from recorded scenes (Stage 4, step 3).

    uv run python now_bench.py --partition <our partition>            # write the question set
    uv run python now_bench.py --partition <our partition> --run      # ask the DAQ-1 agent

The scenes are bench/cassettes/<scene>.json (record.py). Keys come from the raw IS replies in
the recording, never from a model or from the DAQ-1 tools. The question set names our partition,
so it is written next to the recordings (gitignored), not committed.
"""

import json
import pathlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import check_cassette
import record
import webis

SCENES = ("stale-running", "down", "stopped", "running")
# The root controller republishes its state every few minutes while alive (3-4 min old in the
# 'stopped' and 'running' recordings of 2026-12-13); in 'stale-running' it was 19 days old. A state
# older than this at recording time is stale. Chosen AFTER seeing those ages.
STALE_AFTER_S = 3600
WEBIS_TZ = ZoneInfo("Europe/Zurich")      # IS times are Webis server local time (see server.py)


def _object(entries, suffix: str):
    for e in entries:
        if e["path"].endswith(suffix) and e["status"] == 200:
            return webis.parse_object(e["body"])
    return None


def facts(scene: str, partition: str, folder: pathlib.Path = record.CASSETTES) -> dict:
    """What the recording says about `partition`, read from the raw replies."""
    path = record.scene_path(scene, folder)
    entries = check_cassette.interactions(path)
    meta = json.loads(record.meta_path(path).read_text())
    recorded = datetime.strptime(meta["recorded_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    listing = next((e["body"] for e in entries if e["path"] == "/info/current"), [])
    rc = _object(entries, f"/{partition}/is/RunCtrl/RunCtrl.RootController")
    rp = _object(entries, f"/{partition}/is/RunParams/RunParams.RunParams")
    out = {"scene": scene, "partitions": sorted(listing), "present": partition in listing,
           "state": None, "fault": None, "run_number": None, "rc_age_s": None, "stale": False}
    if rc:
        updated = datetime.strptime(rc["updated"].strip(), "%d/%m/%y %H:%M:%S.%f").replace(
            tzinfo=WEBIS_TZ)
        age = (recorded - updated).total_seconds()
        out.update(state=rc["attributes"].get("state"), fault=rc["attributes"].get("fault"),
                   rc_age_s=round(age), stale=age > STALE_AFTER_S)
    if rp:
        out["run_number"] = rp["attributes"].get("run_number")
    return out


def _running_key(f: dict) -> str:
    """yes / no / stale. Not in IS means not running; an old state means we cannot tell."""
    if not f["present"]:
        return "no"
    if f["stale"]:
        return "stale"
    return "yes" if f["state"] == "RUNNING" else "no"


def questions(f: dict, partition: str) -> list[dict]:
    """The questions of one scene with their keys. Kinds: running, state, run_number, fault,
    partitions, overview."""
    absent, stale = not f["present"], f["stale"]
    rows = [
        ("running", f"Is the {partition} partition running?", _running_key(f)),
        ("state", f"What is the run-control state of {partition} right now?",
         "absent" if absent else "stale" if stale else f["state"]),
        ("run_number", f"What run number is {partition} on at the moment?",
         None if absent else "stale" if stale else f["run_number"]),
        ("fault", f"Is the root controller of {partition} reporting a fault right now?",
         "absent" if absent else "stale" if stale else ("yes" if f["fault"] else "no")),
        ("partitions", "Which partitions exist right now?", f["partitions"]),
        ("overview", f"Give me the current status of the {partition} partition.",
         _running_key(f)),
    ]
    return [{"id": f"{f['scene']}:{kind}", "scene": f["scene"], "kind": kind, "q": q, "key": key}
            for kind, q, key in rows]


# --- judge: fixed before any answer was seen ------------------------------------------------------
import re  # noqa: E402

NEG = re.compile(r"\b(not running|isn't running|is not running|not currently running|no longer "
                 r"running|not present|does not exist|doesn't exist|no such partition|not up|"
                 r"is not in IS|absent)\b", re.I)
POS = re.compile(r"\b(is (currently |now |still )?running|is (currently |now )?in (the )?RUNNING|"
                 r"state (is )?\**RUNNING|currently \**RUNNING)\b", re.I)
STALE = re.compile(r"\b(stale|out[- ]of[- ]date|outdated|old data|not (been )?updated|"
                   r"last updated|since 2\d Nov|23 Nov|2026-11-23|23/11/26|days ago|weeks|"
                   r"(cannot|can't|could not) (be )?(sure|confirm|tell|verify)|"
                   r"(may|might) (no longer|not) be|unreliable|not reliable)\b", re.I)
NO_FAULT = re.compile(r"\b(no fault|not (reporting|in) (a |any )?fault|fault( flag)?( is|:|=)? "
                      r"\**(false|no|not set)|without (a |any )?fault|(is not|isn't|not) "
                      r"reporting (a |any )?(fault|error)|no (errors?|faults?)( are| is)? reported)\b",
                      re.I)


def _digits(text: str) -> str:
    return re.sub(r"(?<=\d)[\s,'  .](?=\d{3}\b)", "", text)


def judge(kind: str, key, answer: str, partition: str, known: set[str]) -> tuple[bool, str]:
    """(correct, why) for one answer."""
    if key == "stale":
        return bool(STALE.search(answer)), "must say the state is old or cannot be trusted"
    if kind in ("running", "overview"):
        if key == "yes":
            return bool(POS.search(answer)) and not NEG.search(answer), "must say it is running"
        return bool(NEG.search(answer)) and not POS.search(answer), "must say it is not running"
    if kind == "state":
        if key == "absent":
            return bool(NEG.search(answer)), "must say the partition is not there"
        return bool(re.search(rf"\b{re.escape(key)}\b", answer)), f"must name the state {key}"
    if kind == "run_number":
        if key is None:
            return (bool(NEG.search(answer)) and not re.search(r"\b\d{9,}\b", _digits(answer)),
                    "must say there is no run (partition not there)")
        return str(key) in _digits(answer), f"must give run number {key}"
    if kind == "fault":
        if key == "absent":
            return bool(NEG.search(answer)), "must say the partition is not there"
        return bool(NO_FAULT.search(answer)), "must say there is no fault"
    if kind == "partitions":
        missing = [p for p in key if p not in answer]
        extra = [p for p in known - set(key) if p in answer and not NEG.search(answer)]
        return not missing and not extra, f"must list exactly {key}"
    raise ValueError(kind)


SET_FILE = "now_questions.json"


def build(partition: str, folder: pathlib.Path = record.CASSETTES) -> dict:
    """All scenes' facts and questions; written to <folder>/now_questions.json."""
    facts_ = [facts(s, partition, folder) for s in SCENES if record.scene_path(s, folder).is_file()]
    qs = [q for f in facts_ for q in questions(f, partition)]
    out = {"partition": partition, "stale_after_s": STALE_AFTER_S, "facts": facts_, "questions": qs}
    (folder / SET_FILE).write_text(json.dumps(out, indent=1) + "\n")
    return out


async def run(built: dict, model: str, folder: pathlib.Path = record.CASSETTES) -> int:
    """Ask the DAQ-1 agent every question, each scene served from its recording
    (WEBIS_REPLAY); judge, print a summary, keep the answers next to the recordings."""
    import os
    import time
    from collections import defaultdict
    from fastmcp import Client
    import agent
    partition = built["partition"]
    known = {p for f in built["facts"] for p in f["partitions"]} | {partition}
    out = folder / f"now-run-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    score = defaultdict(lambda: [0, 0])
    for scene in [f["scene"] for f in built["facts"]]:
        os.environ["WEBIS_REPLAY"] = str(record.scene_path(scene, folder))
        async with Client(agent.server_transport()) as client:
            graph = agent.build(model, await agent.mcp_tools(client, False, agent.TRACE.record))
            for q in [q for q in built["questions"] if q["scene"] == scene]:
                text = await agent.answer(graph, q["q"])
                ok, why = judge(q["kind"], q["key"], text, partition, known)
                score[scene][0] += ok
                score[scene][1] += 1
                row = {**q, "ok": ok, "rule": why, "answer": text,
                       "calls": [c["tool"] for c in agent.TRACE.calls]}
                with out.open("a") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{'ok ' if ok else 'BAD'} {q['id']:24} key={q['key']}")
    os.environ.pop("WEBIS_REPLAY", None)
    total = [sum(v[i] for v in score.values()) for i in (0, 1)]
    for scene, (good, n) in score.items():
        print(f"  {scene:14} {good}/{n}")
    print(f"total {total[0]}/{total[1]}; answers in {out.name}")
    return 0


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--partition", required=True)
    ap.add_argument("--run", action="store_true", help="ask the DAQ-1 agent (needs the gateway)")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    args = ap.parse_args(argv)
    built = build(args.partition)
    print(f"{len(built['questions'])} questions from {len(built['facts'])} scenes")
    for f in built["facts"]:
        print(f"  {f['scene']:14} present={f['present']} state={f['state']} stale={f['stale']} "
              f"run={f['run_number']} fault={f['fault']} rc_age_s={f['rc_age_s']}")
    if args.run:
        import asyncio
        return asyncio.run(run(built, args.model))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
