"""Record the cases of cases.py from the real P-BEAST into bench/fixtures/<case>.json.

    uv run python bench/record.py [CASE ...]

Read-only and small: requests of at most 2 h, raw data, halved again when a reply comes close
to the point limit (so nothing is downsampled), 0.2 s between requests.
"""

import sys
import pathlib
import time
from datetime import timedelta

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import catalog  # noqa: E402
import pbeast  # noqa: E402
import replay  # noqa: E402
from cases import CASES, BY_NAME  # noqa: E402

BEFORE, AFTER = timedelta(hours=2, minutes=15), timedelta(hours=1)
CHUNK = 7200
NEAR_LIMIT = 4500
PAUSE = 0.2
RC = ["state", "fault", "errorReasons", "badChildren"]
# Series read with a 2 h look-back by get_run_at and get_lhc_at
LOOK_BACK = ["run_number", "run_type", "recording_enabled", "lumiblock"]
LIGHT = ["rc_state", "run_number", "l1_rate", "l1_triggers"]
UPDATES = ["rc_state", "l1_rate"]
SERVICE = ["initial", "initialL1CT", "OLC"]

requests = 0


def call(fn, *a, **k):
    global requests
    requests += 1
    time.sleep(PAUSE)
    return fn(*a, **k)


def sid_of(partition, name):
    return pbeast.series_id(partition, *catalog.series(name, partition))


def record_series(st, sid, lo, hi):
    """lo/hi in seconds; split until no reply is close to the point limit."""
    reply = call(pbeast.read_series, sid, lo, hi, prev_seconds=0)
    if any(len(r["datapoints"]) >= NEAR_LIMIT for r in reply) and hi - lo > 60:
        mid = (lo + hi) // 2
        record_series(st, sid, lo, mid)
        record_series(st, sid, mid, hi)
        return
    st.add_series(sid, reply, lo * 1000, hi * 1000)


def chunks(lo, hi):
    a = lo
    while a < hi:
        yield a, min(a + CHUNK, hi)
        a += CHUNK


def record(case) -> replay.Store:
    st = replay.Store()
    s0 = int((case.start - BEFORE).timestamp())
    s1 = int((case.start - timedelta(minutes=15)).timestamp())
    e1 = int((case.end + AFTER).timestamp())
    if case.light:
        main = [sid_of("ATLAS", n) for n in LIGHT]
        early = [sid_of("ATLAS", "run_number")]
    else:
        main = [sid_of("ATLAS", n) for n in catalog.SERIES if n not in ("rc_state", "rc_fault")]
        main += [pbeast.series_id("ATLAS", *catalog.run_control("ATLAS", a)) for a in RC]
        main += [pbeast.series_id(p, c, a, o) for p, c, a, o, _ in catalog.CONDITIONS.values()]
        main += [pbeast.series_id("ATLAS", "StopWhileBeamInfo", a, "RunParams.StopWhileBeam")
                 for a in ("reasonString", "causedByString")]
        early = [sid_of("ATLAS", n) for n in LOOK_BACK]
        early += [pbeast.series_id(p, c, a, o) for p, c, a, o, _ in catalog.CONDITIONS.values()]
    for sid in main:
        for a, b in chunks(s1, e1):
            record_series(st, sid, a, b)
    for sid in early:
        for a, b in chunks(s0, s1):
            record_series(st, sid, a, b)
    for name in (UPDATES if not case.light else ["rc_state", "l1_rate"]):
        sid = sid_of("ATLAS", name)
        for a, b in chunks(s1, e1):
            st.add_updates(sid, call(pbeast.read_updates, sid, a, b), a * 1000, b * 1000)
    if case.service_partitions:
        for p in SERVICE:
            sid = pbeast.series_id(p, *catalog.run_control(p))
            for a, b in chunks(s1, e1):
                record_series(st, sid, a, b)
                st.add_updates(sid, call(pbeast.read_updates, sid, a, b), a * 1000, b * 1000)
            for a, b in chunks(s1, e1):
                names = call(pbeast.objects, p, "RCStateInfo", "state", a, b)
                st.add_objects(p, "RCStateInfo", "state", names, a * 1000, b * 1000)
                for attr in ("state", "fault"):
                    pattern = pbeast.series_id(p, "RCStateInfo", attr, "RunCtrl[.].*")
                    reply = call(pbeast.read_series, pattern, a, b, prev_seconds=0, regexp=True)
                    got = {r["tags"]["object"]: r for r in reply}
                    for obj in names:
                        one = got.get(obj)
                        st.add_series(pbeast.series_id(p, "RCStateInfo", attr, obj),
                                      [one] if one else [], a * 1000, b * 1000)
    st.add_names("getPartitionNames", {}, call(pbeast.partitions))
    return st


PARTITIONS = ["ATLAS", "initial", "initialL1CT", "OLC"]
CLASSES = ["RCStateInfo", "HLTSV", "DCM", "SFOngCounters", "LumiBlock", "RunParams",
           "DdcStringInfo", "DdcIntInfo", "DdcFloatInfo", "OCLumi", "FillSummary"]


def record_names(case, st: replay.Store):
    """Listings the agent may ask for: partitions, classes, attributes, and the ATLAS controller
    names per chunk (live these exceed 5000, so get_controllers_at refuses ATLAS)."""
    s1 = int((case.start - timedelta(minutes=15)).timestamp())
    e1 = int((case.end + AFTER).timestamp())
    st.add_names("getPartitionNames", {}, call(pbeast.partitions))
    for p in PARTITIONS:
        st.add_names("getClassNames", {"partition": p}, call(pbeast.classes, p))
        for c in CLASSES:
            try:
                st.add_names("getAttributeNames", {"partition": p, "class": c},
                             call(pbeast.attributes, p, c))
            except pbeast.PBeastError:
                pass                      # class not archived in this partition
    for a, b in chunks(s1, e1):
        st.add_objects("ATLAS", "RCStateInfo", "state",
                       call(pbeast.objects, "ATLAS", "RCStateInfo", "state", a, b),
                       a * 1000, b * 1000)


if __name__ == "__main__":
    out = HERE / "fixtures"
    out.mkdir(exist_ok=True)
    if sys.argv[1:2] == ["--names"]:
        for case in [BY_NAME[n] for n in sys.argv[2:]] or CASES:
            path = out / f"{case.name}.json"
            st = replay.Store.load([path])
            record_names(case, st)
            st.save(path)
            print(f"{case.name}: names added", flush=True)
        print("total requests", requests)
        sys.exit()
    for case in [BY_NAME[n] for n in sys.argv[1:]] or CASES:
        before = requests
        st = record(case)
        record_names(case, st)
        path = out / f"{case.name}.json"
        st.save(path)
        print(f"{case.name}: {len(st.series)} series, {requests - before} requests, "
              f"{path.stat().st_size // 1024} KiB", flush=True)
    print("total requests", requests)
