"""Run Control state, transitions, commands, durations, run metadata, and controllers (6 tools)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from tdaq_contracts import EffectClass
from tdaq_runtime.core import tooling

from .. import catalog, config, pbeast, series, timeutil, validation
from ..errors import PBeastError
from ._common import (
    LAST_N_LOOKBACK_DAYS,
    LAST_N_MAX_CHUNKS,
    LOOK_BACK,
    MAX_CONTROLLERS,
    MAX_LIST,
    MAX_SHOWN_NAMES,
    NO_RUN_STATES,
    RUN_PREV,
    _collect_last_n_changes,
    _load,
    _mode_at,
    _newest_point_before,
    _object_name,
    _parse_past_instant,
    _published,
    _state_at,
    _state_at_summary,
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


def register(tool: Callable[..., Any]) -> dict[str, Callable[..., Any]]:
    """Register the 6 Run Control tools using the given `read_only_tool` decorator."""

    @tool(effect=EffectClass.READ)
    def get_state_at(
        partition: str,
        time: str,
        timezone: str = "",
        look_ahead_minutes: int = 60,
    ) -> dict:
        """Archived Run Control state of `partition` at a point in time, plus next RUNNING entry and,
        when RUNNING, the Physics/StandBy mode.
        """
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="rc.fsm")
        assert part is not None
        t = _parse_past_instant(time, timezone)
        if look_ahead_minutes < 0:
            raise PBeastError("bad_window", "look_ahead_minutes must not be negative")
        at, segs, src = _state_at(part, t, timedelta(minutes=look_ahead_minutes))
        nxt = series.next_entry(segs, t, "RUNNING")
        mode = _mode_at(part, t) if at.known and at.value == "RUNNING" else {}
        r: dict[str, Any] = {
            "summary": _state_at_summary(part, t, at, nxt, look_ahead_minutes, mode.get("mode")),
            "partition": part,
            "available": at.known,
            "time": timeutil.describe(t),
            "state": at.value,
            "running": (at.value == "RUNNING") if at.known else None,
            **mode,
            "basis": at.reason,
            **_published(at),
            "next_running": timeutil.describe(nxt) if nxt else None,
            **src,
        }
        if not at.known:
            r.update(reason="no_data", detail=at.reason)
        return envelope(r, vocabulary="rc.fsm")

    @tool(effect=EffectClass.READ_HEAVY)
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

    @tool(effect=EffectClass.READ_HEAVY)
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
            return envelope(
                err, vocabulary="rc.fsm", not_answered=_COMMAND_SENDER_NOT_ANSWERED
            )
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

    @tool(effect=EffectClass.READ_HEAVY)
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

    @tool(effect=EffectClass.READ)
    def get_run_at(partition: str, time: str, timezone: str = "") -> dict:
        """Run number, run type, recording flag, and lumiblock for `partition` at a time."""
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        t = _parse_past_instant(time, timezone)
        a, b = t - LOOK_BACK, t + timedelta(seconds=1)
        timeutil.check_window(a, b)
        try:
            st, _, _ = _state_at(part, t)
            state = st.value if st.known else None
        except PBeastError as e:
            if e.code != "not_found":
                raise
            state = None

        if state in NO_RUN_STATES:
            return envelope(
                {
                    "partition": part,
                    "time": timeutil.describe(t),
                    "available": False,
                    "run_active": False,
                    "state": state,
                    "reason": "no_active_run",
                },
                vocabulary="is.generic",
            )

        def _read_run_field(key: str):
            try:
                segs, src = _load(part, *catalog.SERIES[key], a, b, prev=RUN_PREV)
                at = series.value_at(segs, t)
                return {
                    "available": at.known,
                    "value": at.value,
                    "basis": at.reason,
                    **_published(at),
                    "series": src["series"],
                }
            except PBeastError as e:
                return e.as_dict()

        items = tooling.parallel_map(
            ("run_number", "run_type", "recording_enabled", "lumiblock"), _read_run_field
        )
        avail = any(i.get("available") for i in items.values())
        r: dict[str, Any] = {
            "partition": part,
            "time": timeutil.describe(t),
            "run_active": None if state is None else True,
            "state": state,
            "available": avail,
            **items,
        }
        if not avail:
            r.update(reason="no_data", detail="no archived run metadata found at this time")
        return envelope(r, vocabulary="is.generic")

    @tool(effect=EffectClass.READ_HEAVY)
    def get_controllers_at(
        partition: str,
        time: str,
        timezone: str = "",
        controller: str = "",
        only_faults: bool = False,
        only_busy: bool = False,
    ) -> dict:
        """Archived Run Control applications of `partition` at a time (`state`, `fault`, `busy`,
        `transition_time`, `last_transition`, `current_transition`).

        Pass `controller` (an object name such as 'RootController') to read one controller. Without
        it, all controllers are read in one query; this assistant reads at most 100 controllers at
        once.
        """
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="rc.fsm")
        assert part is not None
        t = _parse_past_instant(time, timezone)
        a, b = t - LOOK_BACK, t + timedelta(seconds=1)
        timeutil.check_window(a, b)
        b = min(b, timeutil.now())
        read_s, read_e = timeutil.to_seconds(a), timeutil.to_seconds(b)
        attrs = (
            "state",
            "fault",
            "busy",
            "transitionTime",
            "lastTransitionName",
            "currentTransitionName",
        )

        if (controller or "").strip():
            name, err = validation.validate_required_arg(controller, "controller")
            if err is not None:
                return envelope(err, vocabulary="rc.fsm")
            assert name is not None
            short = name.removeprefix("RunCtrl.")

            def _read_one(attr: str):
                segs, _ = _load(part, "RCStateInfo", attr, "RunCtrl." + short, a, b)
                at = series.value_at(segs, t)
                return {short: at.value} if at.known else {}

            fetched = tooling.parallel_map(attrs, _read_one)
        else:
            # Count first (one cheap name lookup) and refuse a regex query over a big partition.
            names = pbeast.objects(part, "RCStateInfo", "state", read_s, read_e)
            if len(names) > MAX_CONTROLLERS:
                shown = sorted(n.removeprefix("RunCtrl.") for n in names)[:MAX_SHOWN_NAMES]
                # A list as long as the name cap was cut off by P-BEAST: the real count is higher.
                at_cap = len(names) >= pbeast.MAX_NAMES
                count = f"at least {len(names)}" if at_cap else str(len(names))
                caveats: list[dict[str, str]] = [
                    {
                        "kind": "capped",
                        "why": (
                            f"Refused fan-out over {count} controllers (tool limit is "
                            f"{MAX_CONTROLLERS}); pass a specific controller name."
                        ),
                    }
                ]
                if len(names) > len(shown):
                    caveats.append({
                        "kind": "truncated",
                        "why": f"Listed only the first {len(shown)} controller names.",
                    })
                return envelope(
                    {
                        "partition": part,
                        "time": timeutil.describe(t),
                        "available": False,
                        "reason": "too_many_objects",
                        "detail": (
                            f"{part} has {count} run controllers archived around this time. This "
                            f"assistant reads at most {MAX_CONTROLLERS} in one query (its own "
                            "limit, not the archive's). Ask the user which controller to read, "
                            "offering only names from `controller_names`, and pass it as "
                            "`controller`."
                        ),
                        "total_controllers": len(names),
                        "total_is_minimum": at_cap,
                        "controller_names": shown,
                        "names_truncated": len(names) > len(shown),
                        "source": f"{pbeast.base_url()}/tdaq/pbeast/getObjectNames",
                    },
                    vocabulary="rc.fsm",
                    caveats=caveats,
                )

            def _read_rc(attr: str):
                sid = pbeast.series_id(part, "RCStateInfo", attr, r"RunCtrl\..*")
                out: dict[str, Any] = {}
                for item in pbeast.read_series(sid, read_s, read_e, prev_seconds=60, regexp=True):
                    cname = _object_name(item).removeprefix("RunCtrl.")
                    at = series.value_at(series.segments(series.points([item])), t)
                    if at.known:
                        out[cname] = at.value
                return out

            fetched = tooling.parallel_map(attrs, _read_rc)

        all_names = sorted(set().union(*(d.keys() for d in fetched.values())))
        rows = [
            {
                "controller": name,
                "state": fetched["state"].get(name),
                "fault": fetched["fault"].get(name),
                "busy": fetched["busy"].get(name),
                "transition_time": fetched["transitionTime"].get(name),
                "last_transition": fetched["lastTransitionName"].get(name) or None,
                "current_transition": fetched["currentTransitionName"].get(name) or None,
            }
            for name in all_names
        ]
        if not rows:
            return envelope(
                {
                    "partition": part,
                    "time": timeutil.describe(t),
                    "available": False,
                    "reason": "no_data",
                    "detail": "no run controller values archived in the 15 minutes before this time",
                    "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
                },
                vocabulary="rc.fsm",
            )
        faulted = [r for r in rows if r["fault"] is True]
        busy_rows = [r for r in rows if r["busy"] is True]
        timed = [
            r
            for r in rows
            if isinstance(r.get("transition_time"), (int, float))
            and not isinstance(r.get("transition_time"), bool)
        ]
        slowest = max(timed, key=lambda r: r["transition_time"]) if timed else None

        shown_rows = rows
        if only_faults:
            shown_rows = faulted
        elif only_busy:
            shown_rows = busy_rows

        truncated = len(shown_rows) > MAX_CONTROLLERS
        caveats = []
        if truncated:
            caveats.append({
                "kind": "truncated",
                "why": f"Showing the first {MAX_CONTROLLERS} of {len(shown_rows)} controllers.",
            })

        return envelope(
            {
                "partition": part,
                "time": timeutil.describe(t),
                "available": bool(rows),
                "total_controllers": len(rows),
                "faulted_count": len(faulted),
                "busy_count": len(busy_rows),
                "slowest_transition": (
                    {
                        "controller": slowest["controller"],
                        "transition_time": slowest["transition_time"],
                        "last_transition": slowest.get("last_transition"),
                    }
                    if slowest is not None
                    else None
                ),
                "controllers": shown_rows[:MAX_CONTROLLERS],
                "truncated": truncated,
                "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
            },
            vocabulary="rc.fsm",
            caveats=caveats,
        )

    return {
        "get_state_at": get_state_at,
        "get_state_transitions": get_state_transitions,
        "get_rc_commands": get_rc_commands,
        "get_state_durations": get_state_durations,
        "get_run_at": get_run_at,
        "get_controllers_at": get_controllers_at,
    }
