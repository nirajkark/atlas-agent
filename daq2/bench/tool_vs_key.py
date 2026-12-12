"""Check the meaning-layer tools ALONE (no model) against the answer key, on the fixtures.

    uv run python bench/tool_vs_key.py [--only anomaly|timeline]

The tool's own reply is turned into a plain answer and scored by the same judge as the model.
If the tool fails here, a model using it cannot be expected to pass.
"""

import argparse
import json
import os
import pathlib
import re
import sys
from datetime import datetime, timedelta

HERE = pathlib.Path(__file__).resolve().parent
os.environ["PBEAST_REPLAY"] = str(HERE / "fixtures")
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import server  # noqa: E402
from judge import verdict  # noqa: E402

WINDOW = re.compile(r"between (\d\d:\d\d) and (\d\d:\d\d) CERN time on (\d+ \w+ \d{4})")


def window(question):
    m = WINDOW.search(question)
    day = datetime.strptime(m[3], "%d %B %Y").date()
    end_day = day + timedelta(days=1) if m[2] < m[1] else day
    return f"{day}T{m[1]}", f"{end_day}T{m[2]}"


def as_answer(category, r):
    if r.get("available") is False:
        return f"Unknown: {r.get('reason')}"
    if category == "anomaly":
        drops = [f for f in r["anomalies"] if f["kind"] != "rate_unknown"]
        if not drops:
            return "No, there were no L1 rate drops while ATLAS was running."
        return f"Yes, the first drop started at {drops[0]['from']['cern_local'][11:19]}."
    if not r["events"]:
        return r["conclusion"]
    return r["conclusion"] + "\n" + "\n".join(f"{e['time']['cern_local'][11:19]} {e['text']}"
                                               for e in r["events"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["anomaly", "timeline"])
    a = ap.parse_args()
    tool = {"anomaly": server.get_rate_anomalies, "timeline": server.get_incident_timeline}
    qs = [q for q in json.loads((HERE / "testset.json").read_text())
          if q["category"] in tool and (not a.only or q["category"] == a.only)]
    bad = 0
    for q in qs:
        r = tool[q["category"]](*window(q["question"]), timezone="CERN")
        ok, why = verdict(q, as_answer(q["category"], r))
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {q['id']} {q['category']:8s} {q['case']:4s} {why}")
    print(f"{len(qs) - bad}/{len(qs)} tool replies match the key")


if __name__ == "__main__":
    main()
