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
