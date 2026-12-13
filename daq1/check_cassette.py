"""Compare a recorded scene with live Webis, request by request (Stage 4, step 3).

    uv run python check_cassette.py --scene running [-n 50] [--seed 1]
Run right after record.py, with the partition still in the same state and the Webis tunnel
open. Read-only. IS values that change by nature (counters, rates, update times) are reported
as "moved"; a different structure, HTTP status or stable value (run state, fault, run number)
is a real difference. DAQ-2's counterpart is daq2/check_replay.py.
"""

import json
import pathlib
import random
import re
from collections import Counter
from urllib.parse import urlsplit

import httpx

UNREACHABLE = "unreachable"


def interactions(path: pathlib.Path) -> list[dict]:
    """The recorded requests of a cassette: path with query, HTTP status and JSON body
    (None if the body was not JSON)."""
    out = []
    for i in json.loads(pathlib.Path(path).read_text())["interactions"]:
        parts = urlsplit(i["request"]["uri"])
        body = i["response"]["body"].get("string", "")
        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            data = None
        out.append({"path": parts.path, "query": parts.query,
                    "status": i["response"]["status"]["code"], "body": data})
    return out


# IS attributes that define a scene: if one of these differs, the recording is not faithful.
STABLE_ATTRS = {"state", "fault", "run_number", "run_type", "badChildren", "errorReasons"}
SAME, MOVED, DIFFERS = "same", "moved", "differs"
# The process manager runs short self-tests that come and go in its IS listing
# (PMG.<host>|<app>@...:TestRCAppRunning:test_app_pmg, ...:TestPMG:test_dummy). They are not part of
# a scene. Rule added on 2026-12-13 AFTER seeing the first live checks (running and stopped each
# had one such difference), decided by the user; covers listing them and reading one that came or
# went. Nothing else is ignored.
SELF_TEST = re.compile(r"^PMG\..*:Test[A-Za-z]*:test_[A-Za-z_]+$")


def _is_object(body) -> bool:
    return (isinstance(body, list) and len(body) >= 3 and isinstance(body[0], str)
            and all(isinstance(a, dict) for a in body[3:]))


def _attrs(body) -> dict:
    return {a.get("name"): a.get("value") for a in body[3:]}


def _names(body) -> list:
    """Names in a listing, without the process manager's passing self-test entries."""
    names = (x if isinstance(x, str) else str(x.get("name")) for x in body)
    return sorted(n for n in names if not SELF_TEST.match(n))


def _self_test_object(path: str) -> bool:
    """A read of one of the process manager's passing self-test entries (see SELF_TEST)."""
    from urllib.parse import unquote
    return bool(SELF_TEST.match(unquote(path.rsplit("/", 1)[-1])))


def compare(recorded: dict, live: dict) -> dict:
    """{'kind': same | moved | differs, 'why': ..., 'moved': [names]} for one request."""
    if recorded["status"] != live["status"] and _self_test_object(recorded["path"]):
        return {"kind": MOVED, "why": "", "moved": ["PMG self-test came or went"]}
    if recorded["status"] != live["status"]:
        return {"kind": DIFFERS, "why": f"HTTP {recorded['status']} -> {live['status']}",
                "moved": []}
    a, b = recorded["body"], live["body"]
    if a == b:
        return {"kind": SAME, "why": "", "moved": []}
    if recorded["status"] != 200:
        ea, eb = (x.get("error") if isinstance(x, dict) else x for x in (a, b))
        return ({"kind": SAME, "why": "", "moved": []} if ea == eb else
                {"kind": DIFFERS, "why": f"error {ea!r} -> {eb!r}", "moved": []})
    if _is_object(a) and _is_object(b):
        if a[:2] != b[:2]:
            return {"kind": DIFFERS, "why": f"object {a[:2]} -> {b[:2]}", "moved": []}
        va, vb = _attrs(a), _attrs(b)
        if va.keys() != vb.keys():
            return {"kind": DIFFERS, "why": "attributes added or removed: "
                    + ", ".join(sorted(va.keys() ^ vb.keys())), "moved": []}
        moved = sorted(k for k in va if va[k] != vb[k])
        stable = [k for k in moved if k in STABLE_ATTRS]
        if stable:
            return {"kind": DIFFERS, "why": "; ".join(f"{k}: {va[k]!r} -> {vb[k]!r}"
                                                      for k in stable), "moved": moved}
        return {"kind": MOVED, "why": "", "moved": moved + (["updated"] if a[2] != b[2] else [])}
    if isinstance(a, list) and isinstance(b, list):
        if _names(a) != _names(b):
            gone, new = sorted(set(_names(a)) - set(_names(b))), sorted(set(_names(b)) - set(_names(a)))
            return {"kind": DIFFERS, "why": f"listing changed: gone {gone[:5]}, new {new[:5]}",
                    "moved": []}
        return {"kind": MOVED, "why": "", "moved": ["listing details"]}
    return {"kind": DIFFERS, "why": "reply of another shape", "moved": []}


def fetch(base_url: str, entry: dict, timeout: float = 10.0) -> dict:
    """The live reply to a recorded request, in the same form as interactions() gives
    (status None when Webis cannot be reached)."""
    url = base_url.rstrip("/") + entry["path"] + (f"?{entry['query']}" if entry["query"] else "")
    try:
        r = httpx.get(url, timeout=timeout)
    except httpx.HTTPError as e:
        return {"path": entry["path"], "query": entry["query"], "status": None,
                "body": None, "error": type(e).__name__}
    try:
        body = r.json()
    except ValueError:
        body = None
    return {"path": entry["path"], "query": entry["query"], "status": r.status_code, "body": body}


def check(path: pathlib.Path, base_url: str, n: int | None = None, seed: int = 1) -> dict:
    """Compare `n` recorded requests (all if None) with live Webis. Faithful when no request
    really differs and none went unanswered."""
    entries = interactions(path)
    if n is not None and n < len(entries):
        entries = random.Random(seed).sample(entries, n)
    kinds, moved, differs = Counter(), Counter(), []
    for e in entries:
        live = fetch(base_url, e)
        if live["status"] is None:
            kinds[UNREACHABLE] += 1
            continue
        c = compare(e, live)
        kinds[c["kind"]] += 1
        moved.update(c["moved"])
        if c["kind"] == DIFFERS:
            differs.append({"path": e["path"], "why": c["why"]})
    return {"checked": len(entries), "counts": dict(kinds),
            "faithful": not differs and not kinds[UNREACHABLE] and bool(entries),
            "differs": differs, "moved_most": moved.most_common(10)}


def offline_check(path: pathlib.Path) -> dict:
    """Without Webis: does the replay (cassette.py) serve every recorded request exactly as
    recorded? The other half of faithfulness (recording vs live is check())."""
    import cassette
    entries = interactions(path)
    cassette.start(path)
    try:
        bad = [e["path"] for e in entries
               if compare(e, fetch("http://webis", e))["kind"] != SAME]
    finally:
        cassette.stop()
    return {"checked": len(entries), "faithful": not bad and bool(entries), "differs": bad}


def report_path(path: pathlib.Path) -> pathlib.Path:
    return path.with_name(path.stem + ".check.json")


def main(argv=None, folder: pathlib.Path | None = None) -> int:
    import argparse
    import os
    from datetime import datetime, timezone
    import record
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True)
    ap.add_argument("-n", type=int, help="check a random sample of n requests (default: all)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--offline", action="store_true",
                    help="only check that the replay serves every recorded reply (no Webis)")
    args = ap.parse_args(argv)
    if args.offline:
        path = record.scene_path(args.scene, folder or record.CASSETTES)
        if not path.is_file():
            print(f"{path.name} not found")
            return 2
        out = offline_check(path)
        print(f"{path.name}: replay {'serves' if out['faithful'] else 'does NOT serve'} "
              f"{out['checked']} recorded replies unchanged")
        return 0 if out["faithful"] else 1
    if os.environ.get("WEBIS_REPLAY"):
        print("WEBIS_REPLAY is set: the check needs live Webis; unset it first.")
        return 2
    path = record.scene_path(args.scene, folder or record.CASSETTES)
    if not path.is_file():
        print(f"{path.name} not found; record it first (record.py)")
        return 2
    import webis
    out = check(path, webis.WEBIS_URL, args.n, args.seed)
    out["scene"] = args.scene
    out["checked_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report_path(path).write_text(json.dumps(out, indent=1) + "\n")
    verdict = "FAITHFUL" if out["faithful"] else "NOT FAITHFUL"
    print(f"{path.name}: {verdict}; {out['checked']} requests checked, {out['counts']}")
    for d in out["differs"][:10]:
        print(f"   differs: {d['path']}: {d['why']}")
    if out["moved_most"]:
        print("   values that moved (normal for live data): "
              + ", ".join(f"{k} x{n}" for k, n in out["moved_most"]))
    return 0 if out["faithful"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
