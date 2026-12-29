"""Windowed & lookback Run Control history tools: transitions, commands, durations (3 tools)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from tdaq_contracts import EffectClass
from tdaq_server_core import tooling

from .. import config, pbeast, validation
from ..domain import catalog, series, timeutil
from ..errors import PBeastError
from ..limits import LAST_N_LOOKBACK_DAYS, LAST_N_MAX_CHUNKS, MAX_LIST
from ..queries import (
    _collect_last_n_changes,
    _load,
    _newest_point_before,
    _parse_past_instant,
    _window,
    envelope,
)

_COMMAND_SENDER_NOT_ANSWERED = [
    {
        "question": "command_sender",
        "why": (
            "IS RCStateInfo does not record sender identity; "
            "check Run Control logs, ERS, or Access Manager."
        ),
    }
]


def get_state_transitions(
    partition: str,
    start: str = "",
    end: str = "",
    timezone: str = "",
    last_n: int | None = None,
) -> dict:
    """Run Control state transitions of `partition`: either all in a time window (`start`,
    `end`, at most 2 h), or the last N (`last_n`), counted within `[start, end]` if given,
    otherwise back from `end` or from the partition's newest archived state.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return envelope(err, vocabulary="rc.fsm")
    assert part is not None

    if last_n is not None:
        if (
            isinstance(last_n, bool)
            or not isinstance(last_n, int)
            or last_n < 1
            or last_n > MAX_LIST
        ):
            raise PBeastError(
                "bad_request", f"last_n must be an integer between 1 and {MAX_LIST}"
            )

    has_start = bool((start or "").strip())
    has_end = bool((end or "").strip())

    # Mode A: Explicit time interval [start, end] (with optional last_n slice)
    if has_start and has_end:
        a, b = _window(start, end, timezone)
        segs, src = _load(part, *catalog.run_control(part), a, b)
        ch = series.changes(segs, a, b)
        if last_n is not None:
            selected = ch[-last_n:]
            truncated = False
        else:
            selected = ch[:MAX_LIST]
            truncated = len(ch) > MAX_LIST
        caveats: list[dict[str, str]] = []
        if truncated:
            caveats.append({
                "kind": "truncated",
                "why": f"Showing the first {MAX_LIST} of {len(ch)} transitions in the window.",
            })
        r: dict[str, Any] = {
            "partition": part,
            "available": bool(segs),
            "mode": "interval_last_n" if last_n is not None else "interval",
            "total": len(ch),
            "returned": len(selected),
            **({"last_n": last_n} if last_n is not None else {}),
            "transitions": [
                {"time": timeutil.describe(t), "from_state": o, "to_state": n}
                for t, o, n in selected
            ],
            "truncated": truncated,
            "cause": "not recorded in the archive; a state change is not the reason for itself",
            **(
                {}
                if segs
                else {"reason": "no_data", "detail": "no archived state in this window"}
            ),
            **src,
        }
        return envelope(r, vocabulary="rc.fsm", caveats=caveats)

    # Mode B: Last N transitions without start (anchor on end or partition's own newest point)
    if last_n is not None and not has_start:
        cls, attr, obj = catalog.run_control(part)
        sid = pbeast.series_id(part, cls, attr, obj)
        if has_end:
            anchor = _parse_past_instant(end, timezone)
        else:
            newest = _newest_point_before(sid, timeutil.now())
            if newest is None:
                return envelope(
                    {
                        "partition": part,
                        "available": False,
                        "reason": "no_data",
                        "detail": (
                            f"no archived state found for {sid} in the last "
                            f"{LAST_N_LOOKBACK_DAYS} days"
                        ),
                        "series": sid,
                    },
                    vocabulary="rc.fsm",
                )
            anchor = newest + timedelta(seconds=1)

        collected, searched_from, searched_to, any_segs, last_src, limit_reached = (
            _collect_last_n_changes(part, cls, attr, obj, anchor, last_n)
        )
        selected = collected[-last_n:]
        caveats = []
        if limit_reached:
            caveats.append({
                "kind": "search_limit_reached",
                "why": (
                    f"Stopped after scanning {LAST_N_MAX_CHUNKS} chunks; "
                    f"found {len(collected)} of {last_n} requested transitions."
                ),
            })
        r = {
            "partition": part,
            "available": any_segs,
            "mode": "last_n",
            "last_n": last_n,
            "total": len(collected),
            "returned": len(selected),
            "transitions": [
                {"time": timeutil.describe(t), "from_state": o, "to_state": n}
                for t, o, n in selected
            ],
            "searched_from": timeutil.describe(searched_from),
            "searched_to": timeutil.describe(searched_to),
            "search_limit_reached": limit_reached,
            "cause": "not recorded in the archive; a state change is not the reason for itself",
            **(
                {}
                if any_segs
                else {
                    "reason": "no_data",
                    "detail": "no archived state found in search range",
                }
            ),
            "series": last_src.get("series") or sid,
            "source": last_src.get("source") or f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }
        if last_src.get("caveats"):
            caveats = [*last_src["caveats"], *caveats]
        return envelope(r, vocabulary="rc.fsm", caveats=caveats)

    raise PBeastError(
        "bad_window",
        "provide both 'start' and 'end' (max 2h), or pass 'last_n' (optionally with 'end')",
    )


def get_rc_commands(
    partition: str,
    start: str = "",
    end: str = "",
    timezone: str = "",
    last_n: int | None = None,
) -> dict:
    """Archived Run Control commands (`lastCmdName`) and FSM transitions (`lastTransitionName`)
    recorded on `partition`'s top controller (`RCStateInfo`), with timestamps.

    Supports both an interval (`start`, `end`, max 2h) and the last N commands (`last_n`).
    `RCStateInfo` does not record who sent a command; the Run Control logs, ERS or the Access
    Manager may.
    """
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return envelope(err, vocabulary="rc.fsm", not_answered=_COMMAND_SENDER_NOT_ANSWERED)
    assert part is not None

    if last_n is not None:
        if (
            isinstance(last_n, bool)
            or not isinstance(last_n, int)
            or last_n < 1
            or last_n > MAX_LIST
        ):
            raise PBeastError(
                "bad_request", f"last_n must be an integer between 1 and {MAX_LIST}"
            )

    has_start = bool((start or "").strip())
    has_end = bool((end or "").strip())
    ctl_obj = "RunCtrl." + config.root_controller(part)
    sender_note = (
        "P-BEAST RCStateInfo does not record who sent a command; sender identity requires "
        "Run Control logs, ERS, or Access Manager."
    )

    if has_start and has_end:
        a, b = _window(start, end, timezone)
        events: list[tuple] = []
        any_segs = False
        series_list: list[str] = []
        caveats: list[dict[str, str]] = []
        for kind, attr in (("transition", "lastTransitionName"), ("command", "lastCmdName")):
            segs, src = _load(part, "RCStateInfo", attr, ctl_obj, a, b)
            series_list.append(src["series"])
            if src.get("caveats"):
                caveats.extend(src["caveats"])
            if segs:
                any_segs = True
            for t, prev_val, new_val in series.changes(segs, a, b):
                if new_val:
                    events.append(
                        (t, kind, str(new_val), str(prev_val) if prev_val else None)
                    )
        events.sort(key=lambda x: x[0])
        selected = events[-last_n:] if last_n is not None else events[:MAX_LIST]
        truncated = last_n is None and len(events) > MAX_LIST
        if truncated:
            caveats.append({
                "kind": "truncated",
                "why": f"Showing the first {MAX_LIST} of {len(events)} archived RC commands.",
            })
        r: dict[str, Any] = {
            "partition": part,
            "controller": ctl_obj,
            "available": any_segs,
            "mode": "interval_last_n" if last_n is not None else "interval",
            "total": len(events),
            "returned": len(selected),
            "truncated": truncated,
            "commands": [
                {"time": timeutil.describe(t), "kind": kind, "name": name, "previous": prev}
                for t, kind, name, prev in selected
            ],
            "sender_note": sender_note,
            "series": series_list,
            "queried_from": timeutil.describe(a),
            "queried_to": timeutil.describe(b),
            "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }
        if not any_segs:
            r.update(
                reason="no_data",
                detail="no archived RC commands or transitions in this window",
            )
        return envelope(
            r,
            vocabulary="rc.fsm",
            caveats=caveats,
            not_answered=_COMMAND_SENDER_NOT_ANSWERED,
        )

    if last_n is not None and not has_start:
        if has_end:
            anchor = _parse_past_instant(end, timezone)
        else:
            newest_map = tooling.parallel_map(
                ("lastTransitionName", "lastCmdName"),
                lambda attr: _newest_point_before(
                    pbeast.series_id(part, "RCStateInfo", attr, ctl_obj), timeutil.now()
                ),
            )
            newest_times = [t for t in newest_map.values() if t is not None]
            if not newest_times:
                return envelope(
                    {
                        "partition": part,
                        "controller": ctl_obj,
                        "available": False,
                        "reason": "no_data",
                        "detail": (
                            f"no archived RC commands or transitions found for {part} in the "
                            f"last {LAST_N_LOOKBACK_DAYS} days"
                        ),
                        "sender_note": sender_note,
                    },
                    vocabulary="rc.fsm",
                    not_answered=_COMMAND_SENDER_NOT_ANSWERED,
                )
            anchor = max(newest_times) + timedelta(seconds=1)

        def _fetch_kind(item: tuple[str, str, int]):
            kind, attr, chunks = item
            return (
                kind,
                pbeast.series_id(part, "RCStateInfo", attr, ctl_obj),
                _collect_last_n_changes(
                    part, "RCStateInfo", attr, ctl_obj, anchor, last_n, max_chunks=chunks
                ),
            )

        fetched = tooling.parallel_map(
            (
                ("transition", "lastTransitionName", LAST_N_MAX_CHUNKS),
                ("command", "lastCmdName", min(3, LAST_N_MAX_CHUNKS)),
            ),
            _fetch_kind,
        )
        events = []
        any_segs = False
        earliest = anchor
        series_list = []
        caveats = []
        any_limit_reached = False
        for _, (kind, sid, (ch, s_from, _, seg_found, last_src, lim)) in fetched.items():
            series_list.append(sid)
            if seg_found:
                any_segs = True
            if s_from < earliest:
                earliest = s_from
            if lim:
                any_limit_reached = True
            if last_src.get("caveats"):
                caveats.extend(last_src["caveats"])
            for t, prev_val, new_val in ch:
                if new_val:
                    events.append(
                        (t, kind, str(new_val), str(prev_val) if prev_val else None)
                    )

        events.sort(key=lambda x: x[0])
        selected = events[-last_n:]
        if any_limit_reached and len(events) < last_n:
            caveats.append({
                "kind": "search_limit_reached",
                "why": (
                    f"Stopped after scanning up to {LAST_N_MAX_CHUNKS} chunks; "
                    f"found {len(events)} of {last_n} requested commands."
                ),
            })
        r = {
            "partition": part,
            "controller": ctl_obj,
            "available": any_segs,
            "mode": "last_n",
            "last_n": last_n,
            "total": len(events),
            "returned": len(selected),
            "commands": [
                {"time": timeutil.describe(t), "kind": kind, "name": name, "previous": prev}
                for t, kind, name, prev in selected
            ],
            "searched_from": timeutil.describe(earliest),
            "searched_to": timeutil.describe(anchor),
            "sender_note": sender_note,
            "series": series_list,
            "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }
        if not any_segs:
            r.update(
                reason="no_data",
                detail="no archived RC commands or transitions found in search range",
            )
        return envelope(
            r,
            vocabulary="rc.fsm",
            caveats=caveats,
            not_answered=_COMMAND_SENDER_NOT_ANSWERED,
        )

    raise PBeastError(
        "bad_window",
        "provide both 'start' and 'end' (max 2h), or pass 'last_n' (optionally with 'end')",
    )


def get_state_durations(
    partition: str,
    start: str,
    end: str,
    timezone: str = "",
) -> dict:
    """Seconds spent in each Run Control state in `[start, end]` (max 2h)."""
    part, err = validation.resolve_partition(partition)
    if err is not None:
        return envelope(err, vocabulary="rc.fsm")
    assert part is not None
    a, b = _window(start, end, timezone)
    segs, src = _load(part, *catalog.run_control(part), a, b)
    total = series.durations(segs, a, b)
    r: dict[str, Any] = {
        "partition": part,
        "available": bool(segs),
        "seconds_per_state": total,
        **src,
    }
    if not segs:
        r.update(reason="no_data", detail="no archived state in this window")
    return envelope(r, vocabulary="rc.fsm")


def register(tool: Callable[..., Any]) -> dict[str, Callable[..., Any]]:
    """Register the 3 Run Control history tools using `read_only_tool`."""
    return {
        "get_state_transitions": tool(effect=EffectClass.READ_HEAVY)(get_state_transitions),
        "get_rc_commands": tool(effect=EffectClass.READ_HEAVY)(get_rc_commands),
        "get_state_durations": tool(effect=EffectClass.READ_HEAVY)(get_state_durations),
    }
