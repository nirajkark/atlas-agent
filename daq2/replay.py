"""Recorded P-BEAST data, served offline in place of the real server.

    PBEAST_REPLAY=<dir>  makes pbeast.get_json answer from the fixtures in <dir>
                         (one JSON file per case, written by bench/record.py).

A raw readSeries reply lists every held value as its first and last publication; a value that
was published once is one point; [ms, null] ends validity. A request returns every held value whose
[first, last] overlaps [from, to], with both ends; if none covers `from`, it also returns the last
publication between from - prevInterval and from. Fixtures store these points for windows
recorded from the real server, and requests are answered by the same rule. A request outside
the recorded windows raises PBeastError('not_recorded'): it is never answered with "no data".
check_replay.py compares replies with the real server.
"""

import json
import pathlib
import re
import threading
from functools import lru_cache

from errors import PBeastError

MS = 1000
_STORE_LOCK = threading.Lock()


_MAX_REGEX_LEN = 256
_NESTED_QUANTIFIER = re.compile(r"\([^)]*[+*?][^)]*\)[+*?{]")


def _compile_series_regex(pattern: str) -> re.Pattern:
    if not isinstance(pattern, str) or len(pattern) > _MAX_REGEX_LEN:
        raise PBeastError("bad_request", f"invalid or overly long series regex: {pattern!r}")
    if _NESTED_QUANTIFIER.search(pattern):
        raise PBeastError("bad_request", f"unsafe nested quantifier in series regex: {pattern!r}")
    try:
        return re.compile(pattern)
    except re.error as e:
        raise PBeastError("bad_request", f"invalid series regex {pattern!r}: {e}") from e


def _key(partition: str, cls: str, attribute: str) -> str:
    return f"{partition}.{cls}.{attribute}"


class Store:
    """Points, publication times, recorded windows and name lists of one or more cases."""

    def __init__(self):
        self.series: dict[str, dict] = {}       # id -> {points, updates, covered}
        self.names: dict[str, list] = {}        # method|params -> list
        self.objects: dict[str, dict] = {}      # partition.class.attribute -> {covered, list}

    # -- recording -----------------------------------------------------------------------
    def add_series(self, sid: str, reply: list, lo_ms: int, hi_ms: int):
        """One raw readSeries reply for exactly one id, covering [lo_ms, hi_ms]."""
        s = self.series.setdefault(sid, {"points": [], "intervals": [], "updates": [],
                                         "covered": [], "is_string": None})
        if "intervals" not in s:
            s["intervals"] = _intervals(s["points"])
        for one in reply:
            if one.get("isString") is not None:
                s["is_string"] = one.get("isString")
            chunk_pts = _merge([list(p) for p in one["datapoints"]])
            s["points"] = _merge(s["points"] + chunk_pts)
            s["intervals"] = _join(s["intervals"] + _intervals(chunk_pts))
        s["covered"] = _union(s["covered"] + [[lo_ms, hi_ms]])

    def add_updates(self, sid: str, ms: list[int], lo_ms: int, hi_ms: int):
        s = self.series.setdefault(sid, {"points": [], "updates": [], "covered": [],
                                         "is_string": None})
        s["updates"] = sorted(set(s["updates"]) | set(ms))
        s.setdefault("updates_covered", [])
        s["updates_covered"] = _union(s["updates_covered"] + [[lo_ms, hi_ms]])

    def add_objects(self, partition, cls, attribute, names, lo_ms, hi_ms):
        o = self.objects.setdefault(_key(partition, cls, attribute), {"covered": [], "list": []})
        o["list"] = sorted(set(o["list"]) | set(names))
        o["covered"] = _union(o["covered"] + [[lo_ms, hi_ms]])

    def add_names(self, method: str, params: dict, names: list):
        self.names[_names_key(method, params)] = names

    # -- files ---------------------------------------------------------------------------
    def save(self, path: pathlib.Path):
        path.write_text(json.dumps({"series": self.series, "names": self.names,
                                    "objects": self.objects}, separators=(",", ":")))

    @classmethod
    def load(cls, paths) -> "Store":
        st = cls()
        raw_intervals: dict[str, list] = {}
        raw_updates: dict[str, set] = {}
        raw_covered: dict[str, list] = {}
        raw_ucovered: dict[str, list] = {}
        raw_is_string: dict[str, object] = {}
        raw_obj_names: dict[str, set] = {}
        raw_obj_covered: dict[str, list] = {}

        for p in paths:
            try:
                d = json.loads(pathlib.Path(p).read_text())
            except (OSError, ValueError) as e:
                raise PBeastError("bad_response", f"cannot load replay fixture {p}: {e}") from e
            if not isinstance(d, dict) or not isinstance(d.get("series"), dict):
                raise PBeastError("bad_response", f"malformed replay fixture {p}")
            for sid, s in d["series"].items():
                if sid not in raw_intervals:
                    raw_intervals[sid] = []
                    raw_updates[sid] = set()
                    raw_covered[sid] = []
                    raw_ucovered[sid] = []
                    raw_is_string[sid] = s.get("is_string")
                elif raw_is_string[sid] is None and s.get("is_string") is not None:
                    raw_is_string[sid] = s.get("is_string")
                file_iv = s["intervals"] if "intervals" in s else _intervals(s.get("points", []))
                raw_intervals[sid].extend(file_iv)
                raw_updates[sid].update(s.get("updates", []))
                raw_covered[sid].extend(s.get("covered", []))
                raw_ucovered[sid].extend(s.get("updates_covered", []))
            for k, v in d.get("names", {}).items():
                if k in st.names and isinstance(st.names[k], list) and isinstance(v, list):
                    st.names[k] = sorted(set(st.names[k]) | set(v))
                else:
                    st.names[k] = v
            for k, o in d.get("objects", {}).items():
                raw_obj_names.setdefault(k, set()).update(o.get("list", []))
                raw_obj_covered.setdefault(k, []).extend(o.get("covered", []))

        # Single-pass merge/sort per series (avoids O(F^2 N log N) and drops redundant points RAM).
        for sid in raw_intervals:
            st.series[sid] = {
                "points": [],
                "intervals": _join(raw_intervals[sid]),
                "updates": sorted(raw_updates[sid]),
                "covered": _union(raw_covered[sid]),
                "updates_covered": _union(raw_ucovered[sid]),
                "is_string": raw_is_string[sid],
            }
        for k in raw_obj_names:
            st.objects[k] = {"list": sorted(raw_obj_names[k]),
                             "covered": _union(raw_obj_covered[k])}
        return st

    # -- serving -------------------------------------------------------------------------
    def read_series(self, params: dict) -> list:
        try:
            sid = params["id"]
            lo = int(params["from"]) * MS
            hi = int(params["to"]) * MS
            prev = int(params.get("prevInterval", 0)) * MS
        except (KeyError, TypeError, ValueError) as e:
            raise PBeastError("bad_request", f"invalid readSeries params: {e}") from e
        if str(params.get("isRegexp", "true")).lower() == "true":
            rx = _compile_series_regex(sid)
            ids = [i for i in self.series if rx.fullmatch(i)]
            if not ids:
                raise PBeastError("not_recorded", f"no recorded series matches {sid!r}")
        else:
            ids = [sid]
        if str(params.get("showAllUpdates", "false")).lower() == "true":
            return [u for i in ids if (u := self._updates(i, lo, hi)) is not None]
        out = []
        for i in ids:
            s = self.series.get(i)
            if s is None or not _inside(s["covered"], lo - prev, hi):
                raise PBeastError("not_recorded", f"{i} was not recorded for "
                                  f"{(lo - prev) // MS}..{hi // MS}")
            pts = _select(s["points"], lo - prev, lo, hi, s.get("intervals"))
            if pts:
                out.append(_reply(i, pts, s.get("is_string")))
        return out

    def _updates(self, sid, lo, hi):
        s = self.series.get(sid)
        if s is None or not _inside(s.get("updates_covered", []), lo, hi):
            raise PBeastError("not_recorded", f"publication times of {sid} were not recorded "
                              f"for {lo // MS}..{hi // MS}")
        ms = [t for t in s["updates"] if lo <= t < hi]       # the server excludes `to`
        return _reply(sid, [[t, 1] for t in ms], False) if ms else None

    def object_names(self, params: dict) -> dict:
        k = _key(params["partition"], params["class"], params["attribute"])
        lo, hi = int(params["from"]) * MS, int(params["to"]) * MS
        o = self.objects.get(k)
        if o is None or not _inside(o["covered"], lo, hi):
            raise PBeastError("not_recorded", f"object names of {k} were not recorded for "
                              f"{lo // MS}..{hi // MS}")
        return {"list": o["list"]}


def _names_key(method, params):
    keep = {k: v for k, v in params.items() if k not in ("maxDataPoints",)}
    return method + "|" + json.dumps(keep, sort_keys=True)


def _merge(points):
    """Union of [ms, value] points, sorted, duplicates removed."""
    seen, out = set(), []
    for t, v in sorted(points, key=lambda p: (p[0], json.dumps(p[1]))):
        k = (t, json.dumps(v))
        if k not in seen:
            seen.add(k)
            out.append([t, v])
    return out


def _union(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _inside(covered, lo, hi) -> bool:
    return lo <= hi and any(a <= lo and hi <= b for a, b in covered)


def _intervals(points):
    """Held values: consecutive equal values form one [first, last] interval."""
    merged, i = [], 0
    while i < len(points):
        t, v = points[i]
        if v is not None and i + 1 < len(points) and json.dumps(points[i + 1][1]) == json.dumps(v):
            merged.append([t, points[i + 1][0], v])
            i += 2
        else:
            merged.append([t, t, v])
            i += 1
    return merged


def _join(intervals):
    """Union of [first, last, value] intervals of several files: same value and overlapping
    (or the same point) become one."""
    out = []
    for a, b, v in sorted(intervals, key=lambda x: (x[0], x[1])):
        if out and json.dumps(out[-1][2]) == json.dumps(v) and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b, v])
    return out


def _select(points, start, lo, hi, intervals=None):
    """Every held value overlapping [lo, hi], with both ends; if no value published before lo
    is still held at lo, also the last publication before lo but not before `start`
    (= lo - prevInterval). Checked against the real server (check_replay.py)."""
    iv = intervals if intervals is not None else _intervals(points)
    pts = []
    for a, b, v in iv:
        if b >= lo and a <= hi:
            pts.append([a, v])
            if b != a:
                pts.append([b, v])
    if not any(a < lo <= b for a, b, _ in iv):
        before = [(a, b, v) for a, b, v in iv if start <= b < lo]
        if before:
            pts.insert(0, [before[-1][1], before[-1][2]])
    return pts


def _reply(sid, pts, is_string):
    p, c, a, o = sid.split(".", 3)
    return {"label": o, "isString": is_string, "tags": {"partition": p, "class": c,
            "attribute": a, "object": o}, "datapoints": pts}


@lru_cache(maxsize=4)
def _load_store_cached(resolved_dir: str) -> Store:
    files = sorted(pathlib.Path(resolved_dir).glob("*.json"))
    if not files:
        raise PBeastError("not_recorded", f"no fixtures in {resolved_dir}")
    return Store.load(files)


def store(directory: str) -> Store:
    key = str(pathlib.Path(directory).resolve())
    with _STORE_LOCK:
        return _load_store_cached(key)


store.cache_clear = _load_store_cached.cache_clear  # preserve test hook


def get_json(directory: str, method: str, params: dict):
    st = store(directory)
    if method == "health":
        return {"healthy": True, "servers": [{"name": "replay"}]}
    if method == "readSeries":
        return st.read_series(params)
    if method == "getObjectNames":
        return st.object_names(params)
    k = _names_key(method, params)
    if k in st.names:
        return {"list": st.names[k]}
    raise PBeastError("not_recorded", f"{method} {params} was not recorded")
