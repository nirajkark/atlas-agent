"""Compare replies served from fixtures with the real P-BEAST, request by request.

    uv run python check_replay.py [-n 40] [-s 1] [CASE ...]

Read-only; picks random series, windows (up to 2 h) and look-backs inside the recorded windows.
"""

import argparse
import json
import pathlib
import random
import time

import pbeast
import replay

FIX = pathlib.Path(__file__).parent / "bench" / "fixtures"


def norm(reply):
    return sorted((r["tags"]["object"], json.dumps(r["datapoints"])) for r in reply)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=40)
    ap.add_argument("-s", "--seed", type=int, default=1)
    ap.add_argument("cases", nargs="*")
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    files = [FIX / f"{c}.json" for c in a.cases] or sorted(FIX.glob("*.json"))
    st = replay.Store.load(files)
    ids = [i for i, s in st.series.items() if s["covered"]]
    upd = [i for i, s in st.series.items() if s.get("updates_covered")]
    bad = 0
    for k in range(a.n):
        kind = "updates" if upd and k % 5 == 4 else "series"
        sid = rnd.choice(upd if kind == "updates" else ids)
        span = rnd.choice((st.series[sid]["updates_covered"] if kind == "updates"
                           else st.series[sid]["covered"]))
        prev = 0 if kind == "updates" else rnd.choice([0, 60, 900, 7200])
        lo_min = span[0] // 1000 + prev
        hi_max = span[1] // 1000
        if hi_max - lo_min < 120:
            continue
        lo = rnd.randint(lo_min, hi_max - 60)
        hi = min(hi_max, lo + rnd.randint(60, 7200))
        if kind == "updates":
            live, rep = pbeast.read_updates(sid, lo, hi), None
            rep = sorted(t for r in st.read_series({"id": sid, "from": lo, "to": hi,
                         "isRegexp": "false", "showAllUpdates": "true"}) for t, _ in r["datapoints"])
            ok = live == rep
        else:
            live = norm(pbeast.read_series(sid, lo, hi, prev_seconds=prev))
            rep = norm(st.read_series({"id": sid, "from": lo, "to": hi, "prevInterval": prev,
                                       "isRegexp": "false"}))
            ok = live == rep
        bad += not ok
        print(("ok  " if ok else "DIFF"), kind, sid, lo, hi, prev, flush=True)
        if not ok:
            print("   live:", str(live)[:300], "\n   rep: ", str(rep)[:300])
        time.sleep(0.2)
    print(f"{bad} differences in {a.n} requests")


if __name__ == "__main__":
    main()
