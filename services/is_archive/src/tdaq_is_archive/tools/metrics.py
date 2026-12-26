"""Archived counters, rates, rate statistics, SFO streams, and LHC conditions (5 tools)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from tdaq_contracts import EffectClass
from tdaq_runtime.core import formatting, tooling

from .. import catalog, pbeast, series, timeutil, validation
from ..errors import PBeastError
from ._common import (
    LOOK_BACK,
    MAX_STREAMS,
    RATE_LOOK_BACK,
    RUN_PREV,
    _load,
    _object_name,
    _parse_past_instant,
    _published,
    _window,
    envelope,
)


def register(tool: Callable[..., Any]) -> dict[str, Callable[..., Any]]:
    """Register the 5 metrics & LHC tools using the given `read_only_tool` decorator."""

    @tool(effect=EffectClass.READ)
    def get_counter_change(
        counter: str,
        partition: str,
        start: str,
        end: str,
        timezone: str = "",
    ) -> dict:
        """Change in a cumulative event counter (`l1_triggers`, `accepted_events`,
        `recorded_events`) in `[start, end]` (max 2h).
        """
        valid = ("l1_triggers", "accepted_events", "recorded_events")
        cname, err = validation.validate_required_arg(counter, "counter")
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert cname is not None
        if cname not in valid:
            raise PBeastError("unknown_counter", f"counter must be one of {valid}")
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        a, b = _window(start, end, timezone)
        segs, src = _load(part, *catalog.SERIES[cname], a, b)
        at_a, at_b = series.value_at(segs, a), series.value_at(segs, b)
        nums = [
            s.value
            for s in segs
            if isinstance(s.value, (int, float)) and not isinstance(s.value, bool)
        ]
        resets = sum(1 for x, y in zip(nums, nums[1:], strict=False) if y < x)
        delta = (
            at_b.value - at_a.value
            if at_a.known
            and at_b.known
            and not resets
            and isinstance(at_a.value, (int, float))
            and isinstance(at_b.value, (int, float))
            and not isinstance(at_a.value, bool)
            and not isinstance(at_b.value, bool)
            else None
        )
        avail = at_a.known and at_b.known
        caveats: list[dict[str, str]] = []
        if resets:
            caveats.append({
                "kind": "counter_reset",
                "why": "counter decreased in the window (new run), so end - start is not a count",
            })
        r: dict[str, Any] = {
            "partition": part,
            "counter": cname,
            "available": avail,
            "start_value": at_a.value,
            "end_value": at_b.value,
            "change": delta,
            "resets": resets,
            "note": (
                "counter decreased in the window (new run), so end - start is not a count"
                if resets
                else None
            ),
            **src,
        }
        if not avail:
            r.update(
                reason="no_data",
                detail="counter values were not archived at both ends of the window",
            )
        return envelope(r, vocabulary="is.generic", caveats=caveats)

    @tool(effect=EffectClass.READ)
    def get_rates_at(partition: str, time: str, timezone: str = "") -> dict:
        """Archived trigger, event-building, HLT, storage, and dead-time rates at a time."""
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        t = _parse_past_instant(time, timezone)
        a, b = t - RATE_LOOK_BACK, t + timedelta(seconds=1)
        timeutil.check_window(a, b)

        def _one(key: str):
            try:
                segs, src = _load(part, *catalog.SERIES[key], a, b)
                at = series.value_at(segs, t)
                return {
                    "available": at.known,
                    "value": at.value,
                    "unit": catalog.RATES[key],
                    "basis": at.reason,
                    **_published(at),
                    "series": src["series"],
                }
            except PBeastError as e:
                return e.as_dict()

        items = tooling.parallel_map(catalog.RATES, _one)
        avail = any(v.get("available") for v in items.values())
        r: dict[str, Any] = {
            "partition": part,
            "time": timeutil.describe(t),
            "available": avail,
            **items,
        }
        if not avail:
            r.update(reason="no_data", detail="no archived rate values found at this time")
        return envelope(r, vocabulary="is.generic")

    @tool(effect=EffectClass.READ_HEAVY)
    def get_rate_statistics(
        rate: str,
        partition: str,
        start: str,
        end: str,
        timezone: str = "",
    ) -> dict:
        """Min, max, and time-weighted mean of a named rate in `[start, end]` (max 2h)."""
        rname, err = validation.validate_required_arg(rate, "rate")
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert rname is not None
        if rname not in catalog.RATES:
            raise PBeastError("unknown_rate", f"rate must be one of {sorted(catalog.RATES)}")
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        a, b = _window(start, end, timezone)
        segs, src = _load(part, *catalog.SERIES[rname], a, b)
        stats = series.statistics(segs, a, b)
        return envelope(
            {
                "partition": part,
                "rate": rname,
                "unit": catalog.RATES[rname],
                "available": stats is not None,
                **(stats or {"reason": "no_data", "detail": "no archived values in this window"}),
                **src,
            },
            vocabulary="is.generic",
        )

    @tool(effect=EffectClass.READ_HEAVY)
    def get_stream_rates_at(partition: str, time: str, timezone: str = "") -> dict:
        """Archived SFO recording rate (Hz) and bandwidth (B/s) per output stream at a time."""
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        t = _parse_past_instant(time, timezone)
        a, b = t - RATE_LOOK_BACK, t + timedelta(seconds=1)
        timeutil.check_window(a, b)
        prefix = "DF.TopMIG-IS:HLT.Counters."
        read_s, read_e = timeutil.to_seconds(a), timeutil.to_seconds(b)

        def _read_attr(attr: str):
            sid = pbeast.series_id(
                part, "SFOngCounters", attr, r"DF\.TopMIG-IS:HLT\.Counters\..*"
            )
            out: dict[str, Any] = {}
            for item in pbeast.read_series(sid, read_s, read_e, prev_seconds=60, regexp=True):
                name = _object_name(item).removeprefix(prefix)
                at = series.value_at(series.segments(series.points([item])), t)
                if at.known:
                    out[name] = at.value
            return out

        fetched = tooling.parallel_map(("WritingEventRate", "WritingDataRate"), _read_attr)
        ev, bw = fetched["WritingEventRate"], fetched["WritingDataRate"]
        rows = [
            {"stream": name, "rate_hz": ev.get(name), "bandwidth_b_s": bw.get(name)}
            for name in sorted(ev.keys() | bw.keys(), key=lambda k: -(bw.get(k) or 0))
        ]
        truncated = len(rows) > MAX_STREAMS
        caveats: list[dict[str, str]] = []
        if truncated:
            caveats.append({
                "kind": "truncated",
                "why": f"Showing top {MAX_STREAMS} of {len(rows)} SFO output streams by bandwidth.",
            })
        r: dict[str, Any] = {
            "partition": part,
            "time": timeutil.describe(t),
            "available": bool(rows),
            "total_streams": len(rows),
            "streams": rows[:MAX_STREAMS],
            "truncated": truncated,
            "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        }
        if not rows:
            r.update(reason="no_data", detail="no archived SFO stream rates found at this time")
        return envelope(r, vocabulary="is.generic", caveats=caveats)

    @tool(effect=EffectClass.READ)
    def get_lhc_at(time: str, timezone: str = "") -> dict:
        """Archived LHC beam energy (GeV) and stable-beams flag from `initial`."""
        t = _parse_past_instant(time, timezone)
        a, b = t - LOOK_BACK, t + timedelta(seconds=1)
        timeutil.check_window(a, b)

        def _one(key: str):
            part, c, attr, o, meaning = catalog.CONDITIONS[key]
            try:
                segs, src = _load(part, c, attr, o, a, b, prev=RUN_PREV)
                at = series.value_at(segs, t)
                val = (
                    formatting.sanitize_text(at.value, max_len=400, sep=" / ")
                    if isinstance(at.value, str)
                    else at.value
                )
                return {
                    "available": at.known,
                    "value": val,
                    "meaning": meaning,
                    "basis": at.reason,
                    **_published(at),
                    "series": src["series"],
                }
            except PBeastError as e:
                return e.as_dict()

        items = tooling.parallel_map(catalog.CONDITIONS, _one)
        avail = any(v.get("available") for v in items.values())
        r: dict[str, Any] = {
            "time": timeutil.describe(t),
            "available": avail,
            **items,
        }
        if not avail:
            r.update(reason="no_data", detail="no archived LHC condition values found at this time")
        return envelope(r, vocabulary="is.generic")

    return {
        "get_counter_change": get_counter_change,
        "get_rates_at": get_rates_at,
        "get_rate_statistics": get_rate_statistics,
        "get_stream_rates_at": get_stream_rates_at,
        "get_lhc_at": get_lhc_at,
    }
