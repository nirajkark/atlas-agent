"""Domain analytics and sweep-line helpers shared across DAQ-2 MCP tools (extracted from server.py).

Centralizes weighted median (O(N log N)), period-sweep boundary extraction, taking-data /
rate-anomaly / problem / stable-beam rules, and bounded parallel reads for multi-series tools.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import math
import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import series
import timeutil
from errors import PBeastError

TAKING_DATA_RULE = "taking data = Run Control state RUNNING and L1 rate above 0"
DIP_FRACTION = 0.10
ANOMALY_RULE = (
    "zero_while_running = Run Control RUNNING and L1 rate 0; dip = RUNNING and L1 "
    f"rate above 0 but below {DIP_FRACTION:.0%} of the median L1 rate while RUNNING "
    "in the asked window; rate_unknown = RUNNING but no L1 rate in force"
)
STABLE_RULE = (
    "stable beams = LHC beam mode STABLE BEAMS; the stable-beams flag is used only "
    "when the beam mode is unknown"
)
FLAG_OLD = timedelta(days=1)


def grafana_url(start_utc: datetime, end_utc: datetime, partition: str = "ATLAS",
                base_url: str | None = None) -> str | None:
    """Build a Grafana dashboard deep-link for [start_utc, end_utc] when GRAFANA_URL is set.

    No internal hostnames are hardcoded: returns None unless `base_url` or env `GRAFANA_URL`
    is explicitly configured with an http/https URL.
    """
    raw = (base_url if base_url is not None else os.environ.get("GRAFANA_URL", "")).strip()
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params["from"] = str(int(start_utc.timestamp() * 1000))
    params["to"] = str(int(end_utc.timestamp() * 1000))
    if partition:
        params["var-partition"] = partition
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def parse_past_instant(time: str, timezone: str = "") -> datetime:
    """Parse an ISO instant and reject future times."""
    t = timeutil.parse(time, timezone)
    if t > timeutil.now():
        raise PBeastError("future_time", "the requested time is in the future")
    return t


def sweep_marks(seg_lists: list[list[series.Segment]], a: datetime, b: datetime,
                staleness: timedelta = series.MAX_STALENESS) -> list[datetime]:
    """Sorted boundary timestamps in [a, b) where any series changes or becomes stale."""
    marks = {a}
    for segs in seg_lists:
        for sg in segs:
            if a < sg.start < b:
                marks.add(sg.start)
            stale_at = sg.end + staleness
            if a < stale_at < b:
                marks.add(stale_at)
    return sorted(marks)


def weighted_median(pairs: list[tuple[float, float]]) -> float | None:
    """Exact weighted median over (value, weight) pairs in O(N log N) time and O(N) memory."""
    valid = [(v, w) for v, w in pairs if w > 0 and math.isfinite(v)]
    if not valid:
        return None
    valid.sort(key=lambda x: x[0])
    total = sum(w for _, w in valid)
    half = total / 2.0
    acc = 0.0
    for i, (val, w) in enumerate(valid):
        acc += w
        if acc > half:
            return val
        if acc == half and i + 1 < len(valid):
            return (val + valid[i + 1][0]) / 2.0
    return valid[-1][0]


def parallel_map(keys, fn, max_workers: int = 4) -> dict:
    """Run independent read-only fetches concurrently (bounded to 4 workers to stay gentle on
    CERN P-BEAST); runs inline when PBEAST_REPLAY is active or only 1 item is requested."""
    items = list(keys)
    if len(items) <= 1 or os.environ.get("PBEAST_REPLAY"):
        return {k: fn(k) for k in items}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
        futs = [(k, pool.submit(fn, k)) for k in items]
        return {k: f.result() for k, f in futs}


def taking_data(state: series.At, rate: series.At) -> tuple[bool | None, str]:
    """(taking data?, why) from the state and the L1 rate at one instant."""
    if not state.known:
        return None, f"the run state is unknown ({state.reason})"
    if state.value != "RUNNING":
        return False, f"no run in progress (state {state.value})"
    if not rate.known:
        return None, f"a run was in progress, but the L1 rate is unknown ({rate.reason})"
    if isinstance(rate.value, bool) or not isinstance(rate.value, (int, float)):
        return None, f"unexpected L1 rate value {rate.value!r}"
    if rate.value > 0:
        return True, f"run in progress (RUNNING) and L1 rate {rate.value} Hz"
    return False, "run in progress (RUNNING), but the L1 rate was 0 Hz: no triggers"


def rate_kind(state: series.At, rate: series.At, dip_below: float | None) -> str | None:
    """Anomaly at one instant, or None (no run, unknown state, or a normal rate)."""
    if not state.known or state.value != "RUNNING":
        return None
    if not rate.known or isinstance(rate.value, bool) or not isinstance(rate.value, (int, float)):
        return "rate_unknown"
    if rate.value <= 0:
        return "zero_while_running"
    if dip_below is not None and rate.value < dip_below:
        return "dip"
    return None


def scan_rates(ssegs, rsegs, a: datetime, b: datetime) -> tuple[list[dict], float | None, bool]:
    """(anomalies with datetime '_from'/'_to', median rate while RUNNING, any run with a rate)
    in [a, b], from run-state and L1-rate segments."""
    marks = sweep_marks([ssegs, rsegs], a, b)
    at = [(m, series.value_at(ssegs, m), series.value_at(rsegs, m)) for m in marks]
    weighted_pairs: list[tuple[float, float]] = []
    for (m, st, r), nxt in zip(at, [*marks[1:], b]):
        if (st.known and st.value == "RUNNING" and r.known
                and not isinstance(r.value, bool) and isinstance(r.value, (int, float))
                and math.isfinite(r.value) and r.value > 0):
            weighted_pairs.append((float(r.value), max(1.0, (nxt - m).total_seconds())))
    median = weighted_median(weighted_pairs)
    dip_below = median * DIP_FRACTION if median else None
    found = []
    for (m, st, r), nxt in zip(at, [*marks[1:], b]):
        kind = rate_kind(st, r, dip_below)
        low = (r.value if r.known and not isinstance(r.value, bool)
               and isinstance(r.value, (int, float)) else None)
        if found and found[-1]["kind"] == kind and found[-1]["_to"] == m:
            found[-1]["_to"] = nxt
            if low is not None:
                found[-1]["lowest_hz"] = (min(found[-1]["lowest_hz"], low)
                                          if found[-1]["lowest_hz"] is not None else low)
        elif kind:
            found.append({"kind": kind, "_from": m, "_to": nxt, "lowest_hz": low})
    return found, median, bool(weighted_pairs)


def problem_state(fault: series.At, reasons: series.At, bad: series.At) -> tuple[bool | None, str]:
    if not fault.known:
        return None, f"the fault flag is unknown ({fault.reason})"
    if fault.value in (1, True):
        return True, "the top run controller had its fault flag set"
    if fault.value in (0, False):
        return False, "the top run controller's fault flag was not set"
    return None, f"unexpected fault value {fault.value!r}"


def stable_beams(mode: series.At, flag: series.At, t: datetime) -> tuple[bool | None, str, list[str]]:
    """(stable beams?, basis, warnings) at one instant."""
    warn = []
    flag_says = flag.value in (1, True) if flag.known else None
    if flag.known and flag.seen and t - flag.seen > FLAG_OLD:
        warn.append(f"the stable-beams flag was last published {timeutil.describe(flag.seen)['cern_local']}, "
                    "more than a day earlier: it may be stale")
    if mode.known:
        stable = mode.value == "STABLE BEAMS"
        if flag_says is not None and flag_says != stable:
            warn.append(f"the stable-beams flag ({flag.value}) disagrees with the beam mode; "
                        "the beam mode is used")
        return stable, f"LHC beam mode was {mode.value}", warn
    if flag_says is None:
        return None, "neither the beam mode nor the stable-beams flag is known", warn
    warn.append("the beam mode is unknown; the stable-beams flag is used instead")
    return flag_says, f"beam mode unknown; stable-beams flag was {flag.value}", warn
