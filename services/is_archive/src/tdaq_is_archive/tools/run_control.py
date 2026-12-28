"""Point-in-time Run Control state, run metadata, and controller tools (3 tools)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from tdaq_contracts import EffectClass
from tdaq_server_core import tooling

from .. import pbeast, validation
from ..domain import catalog, series, timeutil
from ..errors import PBeastError
from ..limits import LOOK_BACK, MAX_CONTROLLERS, MAX_SHOWN_NAMES, NO_RUN_STATES, RUN_PREV
from ..queries import (
    _load,
    _mode_at,
    _object_name,
    _parse_past_instant,
    _published,
    _state_at,
    _state_at_summary,
    envelope,
)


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


def register(tool: Callable[..., Any]) -> dict[str, Callable[..., Any]]:
    """Register the 3 point-in-time Run Control tools using `read_only_tool`."""
    return {
        "get_state_at": tool(effect=EffectClass.READ)(get_state_at),
        "get_run_at": tool(effect=EffectClass.READ)(get_run_at),
        "get_controllers_at": tool(effect=EffectClass.READ_HEAVY)(get_controllers_at),
    }
