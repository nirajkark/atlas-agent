"""Incident timeline (upgrade plan A1): what happened, in time order, from several series.

The timeline gives the order of recorded changes, never their causes: two events close in
time are not evidence that one led to the other.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

from tdaq_common import tdaq

import series
import timeutil

# Order of kinds at the same instant: outside conditions first, then the run, then its signals.
KINDS = ("beam", "run", "state", "fault", "error", "rate", "stop_reason")


@dataclass(frozen=True)
class Event:
    time: datetime
    kind: str
    text: str
    detail: dict = field(default_factory=dict)


def ordered(events: list[Event]) -> list[Event]:
    """Events by time; at the same instant by KINDS, ending events before starting, then text."""
    return sorted(events, key=lambda e: (e.time, KINDS.index(e.kind),
                                         0 if e.text.endswith("ends") else 1, e.text))


def state_events(segs: list, start: datetime, end: datetime) -> list[Event]:
    """One event per Run Control state change in [start, end], with the seconds spent in the
    new state (capped by staleness at the trailing window end; omitted for EOV None)."""
    ch = series.changes(segs, start, end)
    by_start = {s.start: s for s in segs}
    out = []
    for i, (t, old, new) in enumerate(ch):
        nxt = ch[i + 1][0] if i + 1 < len(ch) else None
        seg = by_start.get(t)
        detail: dict = {"from": old, "to": new}
        if new is None:
            text = f"Run Control state no longer published after {old}: unknown from here"
        else:
            if nxt is not None:
                stop_at = nxt
                held_to_end = False
            else:
                stale_cap = seg.end + series.MAX_STALENESS if seg is not None else end
                stop_at = min(end, stale_cap)
                held_to_end = end <= stale_cap
            detail["held_seconds"] = round(max(0.0, (stop_at - t).total_seconds()), 1)
            if held_to_end:
                detail["held_to_end"] = True
            elif nxt is None:
                detail["stale_after_end"] = True
            if old is None:
                text = f"Run Control state published again: {new} (unknown before)"
            else:
                text = f"Run Control state {old} -> {new}"
        out.append(Event(t, "state", text, detail))
    return out


def _on(v) -> bool | None:
    if v is None:
        return None
    return bool(v) if isinstance(v, (bool, int)) else v in (1, True)


def fault_events(segs: list, start: datetime, end: datetime, who: str) -> list[Event]:
    """The top controller's fault flag being set or cleared in [start, end]."""
    out = []
    for t, old, new in series.changes(segs, start, end):
        n_on, o_on = _on(new), _on(old)
        if n_on is None:
            out.append(Event(t, "fault", f"{who} fault flag no longer published: unknown from here",
                             {"fault": None}))
        elif o_on is None:
            out.append(Event(t, "fault",
                             f"{who} fault flag published again: {'set' if n_on else 'clear'} (unknown before)",
                             {"fault": n_on, "unknown_before": True}))
        elif n_on != o_on:
            out.append(Event(t, "fault", f"{who} fault flag {'set' if n_on else 'cleared'}",
                             {"fault": n_on}))
    return out


# errorReasons entries read "<child>: <text> (<CODE>)" (child names may include colons like
# DF.TopMIG-IS:HLT; codes may include digits like ERR1).
REASON = re.compile(r"^(?P<child>.+?):\s+(?P<text>.*?)\s*(?:\((?P<code>[A-Z0-9_]+)\))?$")


def flat(v) -> list[str]:
    """errorReasons / badChildren are archived as lists of one-item lists (or scalar)."""
    if v is None:
        return []
    if not isinstance(v, list):
        return [str(v)]
    out = []
    for x in v:
        out.extend(flat(x) if isinstance(x, list) else [str(x)])
    return out


def reason(text: str) -> dict:
    clean = tdaq.sanitize_text(str(text), max_len=300, sep=" ")
    m = REASON.match(clean)
    return ({"child": m["child"].strip(), "text": m["text"], "code": m["code"]} if m
            else {"child": None, "text": clean, "code": None})


# E4 (2 June 2025) fanned out to 200+ reasons at once; list a few per change, count the rest.
MAX_ERRORS_PER_CHANGE = 10


def error_events(segs: list, start: datetime, end: datetime, who: str) -> list[Event]:
    """Error reasons of the top controller that appear or clear in [start, end]; at most
    MAX_ERRORS_PER_CHANGE of each per change, then one event with the number left out.

    End-of-validity (new is None) means the controller stopped publishing: never report active
    errors as cleared on EOV.
    """
    out = []
    for t, old, new in series.changes(segs, start, end):
        if new is None:
            out.append(Event(t, "error",
                             f"{who} error reasons no longer published: unknown from here",
                             {"unknown": True}))
            continue
        if old is None:
            after = flat(new)
            for r in after[:MAX_ERRORS_PER_CHANGE]:
                d = reason(r)
                out.append(Event(t, "error",
                                 f"{who} error present on republish (unknown before): {r}",
                                 {"child": d["child"], "message": d["text"], "code": d["code"],
                                  "added": True, "unknown_before": True}))
            if len(after) > MAX_ERRORS_PER_CHANGE:
                more = len(after) - MAX_ERRORS_PER_CHANGE
                out.append(Event(t, "error",
                                 f"{who}: {more} more errors present on republish (unknown before)",
                                 {"more": more, "added": True, "unknown_before": True}))
            continue
        before, after = flat(old), flat(new)
        before_set, after_set = set(before), set(after)
        for word, rs, added in (("reported", [r for r in after if r not in before_set], True),
                                ("cleared", [r for r in before if r not in after_set], False)):
            for r in rs[:MAX_ERRORS_PER_CHANGE]:
                d = reason(r)
                out.append(Event(t, "error", f"{who} error {word}: {r}",
                                 {"child": d["child"], "message": d["text"], "code": d["code"],
                                  "added": added}))
            if len(rs) > MAX_ERRORS_PER_CHANGE:
                more = len(rs) - MAX_ERRORS_PER_CHANGE
                out.append(Event(t, "error", f"{who}: {more} more errors {word} at the same time",
                                 {"more": more, "added": added}))
    return out


RATE_TEXT = {"zero_while_running": "L1 rate 0 Hz while RUNNING",
             "dip": "L1 rate dip",
             "rate_unknown": "L1 rate unknown while RUNNING"}


def rate_events(found: list[dict], end: datetime, dip_below: float | None) -> list[Event]:
    """Start and end of each rate anomaly (from the server's _scan_rates, with datetime
    "_from"/"_to"). The end event is left out when the anomaly lasts to the window end."""
    out = []
    for f in found:
        t0, t1 = f["_from"], f["_to"]
        sec = round((t1 - t0).total_seconds(), 1)
        low = f"; lowest {f['lowest_hz']} Hz" if f.get("lowest_hz") is not None else ""
        thr = (f" (threshold {round(dip_below, 1)} Hz)" if f["kind"] == "dip" and dip_below
               else "")
        info = {"anomaly": f["kind"], "seconds": sec, "lowest_hz": f.get("lowest_hz")}
        out.append(Event(t0, "rate", f"{RATE_TEXT[f['kind']]} starts{thr}{low}; lasts {sec} s"
                         + (", still at the end of the window" if t1 >= end else ""), info))
        if t1 < end:
            out.append(Event(t1, "rate", f"{RATE_TEXT[f['kind']]} ends", info))
    return out


def beam_events(segs: list, start: datetime, end: datetime) -> list[Event]:
    """LHC beam mode changes in [start, end] (archived in partition initial)."""
    out = []
    for t, old, new in series.changes(segs, start, end):
        if new is None:
            out.append(Event(t, "beam", f"LHC beam mode no longer published after {old}: unknown "
                             "from here", {"from": old, "to": None}))
        elif old is None:
            out.append(Event(t, "beam", f"LHC beam mode published again: {new} (unknown before)",
                             {"from": None, "to": new, "unknown_before": True}))
        else:
            out.append(Event(t, "beam", f"LHC beam mode {old} -> {new}", {"from": old, "to": new}))
    return out


def stop_reason_events(reason_segs: list, by_segs: list, start: datetime,
                       end: datetime) -> list[Event]:
    """Stop reasons recorded by Run Control (RunParams.StopWhileBeam): one publication per stop
    during beam, e.g. reason BeamDump caused by LHC. This is the one cause the archive records;
    it is reported as recorded, with its source."""
    by = [(s.start, ", ".join(flat(s.value))) for s in by_segs if s.value is not None]
    out = []
    for s in reason_segs:
        if s.value is None or not start <= s.start <= end:
            continue
        why = tdaq.sanitize_text(", ".join(flat(s.value)), max_len=200, sep=" ")
        if not why:
            continue
        near = [(abs((t - s.start).total_seconds()), v) for t, v in by
                if abs((t - s.start).total_seconds()) <= 5 and v]
        raw_cause = min(near, key=lambda kv: kv[0])[1] if near else None
        cause = tdaq.sanitize_text(raw_cause, max_len=120, sep=" ") if raw_cause else None
        out.append(Event(s.start, "stop_reason",
                         f"Stop reason recorded by Run Control: {why}"
                         + (f" (caused by {cause})" if cause else ""),
                         {"reason": why, "caused_by": cause}))
    return out


def run_events(segs: list, start: datetime, end: datetime) -> list[Event]:
    """A new run number in [start, end] (from LumiBlock, republished during a run).

    Tracks the last known non-None run number across EOV gaps so resuming the same run
    after an EOV is not misreported as a new run.
    """
    out = []
    last_known = None
    for s in segs:
        if s.start < start and s.value is not None:
            last_known = s.value
    for t, old, new in series.changes(segs, start, end):
        if old is not None:
            last_known = old
        if new is None:
            continue
        if old is None:
            if last_known is not None and new == last_known:
                continue
            prev = last_known
            text = (f"Run number {prev} -> {new}" if prev is not None
                    else f"Run number published: {new} (unknown before)")
            out.append(Event(t, "run", text, {"from": prev, "to": new}))
        else:
            out.append(Event(t, "run", f"Run number {old} -> {new}", {"from": old, "to": new}))
        last_known = new
    return out


def counts(events: list[Event]) -> dict:
    """Number of events per kind, in the order of KINDS, kinds without events left out."""
    return {k: n for k in KINDS if (n := sum(e.kind == k for e in events))}


MAX_EVENTS = 60


def cap(events: list[Event], n: int = MAX_EVENTS) -> tuple[list[Event], int]:
    """The first n events in time order and the number left out (ask for a shorter window)."""
    ev = ordered(events)
    return ev[:n], max(0, len(ev) - n)


def as_dict(e: Event) -> dict:
    """An event for a tool reply: the time in CERN local time and UTC, kind, text, details."""
    core = {"time": timeutil.describe(e.time), "kind": e.kind, "text": e.text}
    return {**{k: v for k, v in e.detail.items() if k not in core}, **core}


# The five states a STOP passes through (RunControl); idle states such as NONE are not steps.
STOP_STEPS = ("ROIBSTOPPED", "DCSTOPPED", "HLTSTOPPED", "SFOSTOPPED", "GTHSTOPPED")


def conclusion(events: list[Event], who: str, when: str,
               ongoing_stop_step: tuple[str, float, bool] | None = None) -> str:
    """One-paragraph summary: how many events of each kind, the longest stop step (where a
    stop got stuck), and any recorded stop reason. No causes."""
    if not events and not ongoing_stop_step:
        return f"No recorded changes {when}."
    if events:
        n = counts(events)
        parts = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in n.items())
        text = f"{who} {when}: {len(events)} events ({parts}), in time order below."
    else:
        text = f"No recorded changes {when}."
    steps = [e for e in events if e.kind == "state" and e.detail.get("to") in STOP_STEPS
             and "held_seconds" in e.detail]
    best = max(steps, key=lambda x: x.detail["held_seconds"]) if steps else None
    if ongoing_stop_step and (best is None or ongoing_stop_step[1] > best.detail["held_seconds"]):
        st_name, st_sec, to_end = ongoing_stop_step
        text += (f" Longest stop step: {st_name} held {round(st_sec, 1)} s (already active at window start"
                 + (", still at the end of the window" if to_end else "") + ").")
    elif best is not None:
        text += (f" Longest stop step: {best.detail['to']} held {best.detail['held_seconds']} s from "
                 f"{timeutil.describe(best.time)['cern_local']}"
                 + (" (still at the end of the window)" if best.detail.get("held_to_end") else "") + ".")
    for e in events:
        if e.kind == "stop_reason":
            text += f" {e.text}."
    return text + " The order of events does not show what caused what."
