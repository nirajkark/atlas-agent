"""Incident timeline (upgrade plan A1): what happened, in time order, from several series.

The timeline gives the order of recorded changes, never their causes: two events close in
time are not evidence that one led to the other.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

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
    """Events by time; at the same instant by KINDS, then by text, so the order is stable."""
    return sorted(events, key=lambda e: (e.time, KINDS.index(e.kind), e.text))


def state_events(segs: list, start: datetime, end: datetime) -> list[Event]:
    """One event per Run Control state change in [start, end], with the seconds spent in the
    new state (until the next change, or until `end` with held_to_end) so slow steps show."""
    ch = series.changes(segs, start, end)
    out = []
    for i, (t, old, new) in enumerate(ch):
        nxt = ch[i + 1][0] if i + 1 < len(ch) else None
        held = {"held_seconds": round(((nxt or end) - t).total_seconds(), 1)}
        if nxt is None:
            held["held_to_end"] = True
        if new is None:
            text = f"Run Control state no longer published after {old}: unknown from here"
        elif old is None:
            text = f"Run Control state published again: {new} (unknown before)"
        else:
            text = f"Run Control state {old} -> {new}"
        out.append(Event(t, "state", text, {"from": old, "to": new, **held}))
    return out


def _on(v) -> bool | None:
    return None if v is None else v in (1, True)


def fault_events(segs: list, start: datetime, end: datetime, who: str) -> list[Event]:
    """The top controller's fault flag being set or cleared in [start, end]."""
    out = []
    for t, old, new in series.changes(segs, start, end):
        if _on(new) is None:
            out.append(Event(t, "fault", f"{who} fault flag no longer published: unknown from here",
                             {"fault": None}))
        elif _on(new) != _on(old):
            out.append(Event(t, "fault", f"{who} fault flag {'set' if _on(new) else 'cleared'}",
                             {"fault": _on(new)}))
    return out


# errorReasons entries read "<child>: <text> (<CODE>)" (RunControl code; codes seen:
# APPLICATION_ERROR, BAD_HOST, APPLICATION_DEAD).
REASON = re.compile(r"^(?P<child>[^:]+):\s*(?P<text>.*?)\s*(?:\((?P<code>[A-Z_]+)\))?$")


def flat(v) -> list[str]:
    """errorReasons / badChildren are archived as lists of one-item lists."""
    out = []
    for x in v or []:
        out.extend(flat(x) if isinstance(x, list) else [str(x)])
    return out


def reason(text: str) -> dict:
    m = REASON.match(text)
    return ({"child": m["child"].strip(), "text": m["text"], "code": m["code"]} if m
            else {"child": None, "text": text, "code": None})


# E4 (2 June 2025) fanned out to 200+ reasons at once; list a few per change, count the rest.
MAX_ERRORS_PER_CHANGE = 10


def error_events(segs: list, start: datetime, end: datetime, who: str) -> list[Event]:
    """Error reasons of the top controller that appear or clear in [start, end]; at most
    MAX_ERRORS_PER_CHANGE of each per change, then one event with the number left out."""
    out = []
    for t, old, new in series.changes(segs, start, end):
        before, after = flat(old), flat(new)
        for word, rs, added in (("reported", [r for r in after if r not in before], True),
                                ("cleared", [r for r in before if r not in after], False)):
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
        else:
            out.append(Event(t, "beam", f"LHC beam mode {old} -> {new}", {"from": old, "to": new}))
    return out


def stop_reason_events(reason_segs: list, by_segs: list, start: datetime,
                       end: datetime) -> list[Event]:
    """Stop reasons recorded by Run Control (RunParams.StopWhileBeam): one publication per stop
    during beam, e.g. reason BeamDump caused by LHC. This is the one cause the archive records;
    it is reported as recorded, with its source."""
    by = {s.start: ", ".join(flat(s.value)) for s in by_segs if s.value is not None}
    out = []
    for s in reason_segs:
        if s.value is None or not start <= s.start <= end:
            continue
        why = ", ".join(flat(s.value))
        cause = by.get(s.start) or next((v for t, v in by.items()
                                        if abs((t - s.start).total_seconds()) <= 5), None)
        out.append(Event(s.start, "stop_reason",
                         f"Stop reason recorded by Run Control: {why}"
                         + (f" (caused by {cause})" if cause else ""),
                         {"reason": why, "caused_by": cause}))
    return out


def run_events(segs: list, start: datetime, end: datetime) -> list[Event]:
    """A new run number in [start, end] (from LumiBlock, republished during a run)."""
    return [Event(t, "run", f"Run number {old} -> {new}", {"from": old, "to": new})
            for t, old, new in series.changes(segs, start, end) if new is not None]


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


def conclusion(events: list[Event], who: str, when: str) -> str:
    """One-paragraph summary: how many events of each kind, the longest stop step (where a
    stop got stuck), and any recorded stop reason. No causes."""
    if not events:
        return f"No recorded changes {when}."
    n = counts(events)
    parts = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in n.items())
    text = f"{who} {when}: {len(events)} events ({parts}), in time order below."
    steps = [e for e in events if e.kind == "state" and e.detail.get("to") in STOP_STEPS]
    if steps:
        e = max(steps, key=lambda x: x.detail["held_seconds"])
        text += (f" Longest stop step: {e.detail['to']} held {e.detail['held_seconds']} s from "
                 f"{timeutil.describe(e.time)['cern_local']}"
                 + (" (still at the end of the window)" if e.detail.get("held_to_end") else "") + ".")
    for e in events:
        if e.kind == "stop_reason":
            text += f" {e.text}."
    return text + " The order of events does not show what caused what."
