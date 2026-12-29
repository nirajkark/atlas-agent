"""Shared P-BEAST query helpers, provenance envelope attachment, and lookback walks."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import pbeast
from .domain import catalog, series, timeutil
from .errors import PBeastError
from .limits import (
    LAST_N_LOOKBACK_DAYS,
    LAST_N_MAX_CHUNKS,
    LOOK_BACK,
    MAX_LIST,
    MAX_SEGMENTS,
    MAX_SEGMENTS_HARD,
    RUN_PREV,
    TIER,
)


def _object_name(item: dict[str, Any]) -> str:
    """IS object name of one series in a `readSeries` reply.

    P-BEAST names each series in `tags.object` and `label` (e.g. "RunCtrl.RootController");
    there is no `target` field. Reading `target` crashed every regexp query (KeyError).
    """
    raw_tags = item.get("tags")
    tags = raw_tags if isinstance(raw_tags, dict) else {}
    name = tags.get("object") or item.get("label")
    if isinstance(name, str) and name:
        return name
    raise PBeastError("bad_response", "readSeries returned a series without an object name")


def envelope(
    payload: dict[str, Any],
    *,
    vocabulary: str | None = None,
    caveats: list[dict[str, str]] | None = None,
    not_answered: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Attach Tier-2 provenance fields (`tier`, `vocabulary`, `caveats`, `not_answered`)."""
    out = dict(payload)
    out.setdefault("tier", TIER)
    if vocabulary is not None:
        out.setdefault("vocabulary", vocabulary)

    merged_caveats: list[dict[str, str]] = []
    for item in out.get("caveats") or []:
        if item not in merged_caveats:
            merged_caveats.append(item)
    for item in caveats or []:
        if item not in merged_caveats:
            merged_caveats.append(item)
    if merged_caveats:
        out["caveats"] = merged_caveats

    if not_answered:
        existing_na = list(out.get("not_answered") or [])
        for item in not_answered:
            if item not in existing_na:
                existing_na.append(item)
        out["not_answered"] = existing_na

    return out


def _filtered(names: list[str], needle: str) -> dict[str, Any]:
    q = (needle or "").strip().lower()
    m = [x for x in names if q in x.lower()]
    at_server_cap = len(names) >= pbeast.MAX_NAMES
    list_truncated = len(m) > MAX_LIST
    truncated = list_truncated or at_server_cap
    caveats: list[dict[str, str]] = []
    if at_server_cap:
        caveats.append({
            "kind": "server_cap",
            "why": (
                f"P-BEAST returned {len(names)} names (the MAX_NAMES={pbeast.MAX_NAMES} cap); "
                "additional names may exist in the archive."
            ),
        })
    if list_truncated:
        caveats.append({
            "kind": "truncated",
            "why": (
                f"Showing the first {MAX_LIST} of {len(m)} matching names; "
                "pass a more specific name_contains filter to narrow the list."
            ),
        })
    out: dict[str, Any] = {
        "available": True,
        "total": len(m),
        "names": m[:MAX_LIST],
        "truncated": truncated,
    }
    if caveats:
        out["caveats"] = caveats
    return out


def _parse_past_instant(time_str: str, tz: str) -> datetime:
    t = timeutil.parse(time_str, tz)
    if t > timeutil.now():
        raise PBeastError(
            "future_time",
            "that time is in the future; P-BEAST only holds archived past data",
        )
    return t


def _window(start: str, end: str, tz: str) -> tuple[datetime, datetime]:
    a, b = timeutil.parse(start, tz), timeutil.parse(end, tz)
    timeutil.check_window(a, b)
    return a, min(b, timeutil.now())


def _load(
    partition: str,
    cls: str,
    attr: str,
    obj: str,
    a: datetime,
    b: datetime,
    prev: int = 60,
) -> tuple[list[series.Segment], dict[str, Any]]:
    sid = pbeast.series_id(partition, cls, attr, obj)
    pts = series.points(
        pbeast.read_series(sid, timeutil.to_seconds(a), timeutil.to_seconds(b), prev_seconds=prev)
    )
    meta: dict[str, Any] = {
        "series": sid,
        "points": len(pts),
        "source": f"{pbeast.base_url()}/tdaq/pbeast/readSeries",
        "queried_from": timeutil.describe(a),
        "queried_to": timeutil.describe(b),
    }
    if series.maybe_downsampled(pts):
        msg = "the server may have downsampled this series; exact change times are approximate"
        meta["warning"] = msg
        meta["caveats"] = [{"kind": "downsampled", "why": msg}]
    return series.segments(pts), meta


def _published(at: series.At) -> dict[str, Any]:
    return {
        "published_before": timeutil.describe(at.seen) if at.seen else None,
        "published_after": timeutil.describe(at.after) if at.after else None,
    }


def _state_at(
    partition: str,
    t: datetime,
    look_ahead: timedelta = timedelta(seconds=1),
) -> tuple[series.At, list[series.Segment], dict[str, Any]]:
    a, b = t - LOOK_BACK, t + look_ahead
    timeutil.check_window(a, b)
    b = min(b, timeutil.now())
    segs, src = _load(partition, *catalog.run_control(partition), a, b)
    at = series.value_at(segs, t)
    return at, segs, src


def _state_at_summary(
    part: str,
    t: datetime,
    at: series.At,
    nxt: datetime | None,
    look_ahead_minutes: int,
    mode: str | None = None,
) -> str:
    """One plain sentence that answers 'was it running at T?', including the next RUNNING entry."""
    when = timeutil.describe(t)["cern_local"]
    if not at.known:
        return (
            f"The Run Control state of {part} at {when} is not known from the archive "
            f"({at.reason})."
        )
    if at.value == "RUNNING":
        return (
            f"{part} was RUNNING in {mode} mode at {when}."
            if mode
            else f"{part} was RUNNING at {when} (Physics/StandBy mode unknown)."
        )
    head = f"{part} was not running at {when} (state {at.value})"
    if nxt is not None:
        return f"{head}; it entered RUNNING at {timeutil.describe(nxt)['cern_local']}."
    return (
        f"{head}; no change to RUNNING is archived in the following "
        f"{look_ahead_minutes} minutes."
    )


def _mode_at(part: str, t: datetime) -> dict[str, Any]:
    """Physics/StandBy mode of a RUNNING partition, as the Run Status page header gives it
    (`ATLAS.js` printHeader: `RunParams.Ready4Physics.ready4physics` true -> Physics, else StandBy).
    """
    try:
        segs, src = _load(
            part,
            *catalog.series("ready4physics", part),
            t - LOOK_BACK,
            t + timedelta(seconds=1),
            prev=RUN_PREV,
        )
    except PBeastError as e:
        return {"mode": None, "mode_note": f"Ready4Physics not read ({e.code}): mode unknown"}
    at = series.value_at(segs, t)
    if not at.known:
        return {"mode": None, "mode_note": f"Ready4Physics: {at.reason}; mode unknown"}
    physics = at.value in (1, True) or str(at.value).strip().lower() in ("1", "true")
    return {
        "mode": "Physics" if physics else "StandBy",
        "ready4physics": at.value,
        "ready4physics_published": _published(at),
        "ready4physics_series": src["series"],
    }


def _newest_point_before(
    sid: str,
    before: datetime,
    lookback_days: int = LAST_N_LOOKBACK_DAYS,
) -> datetime | None:
    """Find the newest archived timestamp of `sid` at or before `before` in 1 P-BEAST call."""
    end_s = timeutil.to_seconds(before)
    pts = series.points(
        pbeast.read_series(sid, max(0, end_s - 60), end_s, prev_seconds=lookback_days * 86400)
    )
    non_null = [p.time for p in pts if p.value is not None and p.time <= before]
    return max(non_null) if non_null else None


def _collect_last_n_changes(
    part: str,
    cls: str,
    attr: str,
    obj: str,
    anchor: datetime,
    last_n: int,
    max_chunks: int = LAST_N_MAX_CHUNKS,
) -> tuple[list[tuple], datetime, datetime, bool, dict[str, Any], bool]:
    """Walk backwards from `anchor` in 2h chunks, jumping over empty archive gaps via prevInterval."""
    sid = pbeast.series_id(part, cls, attr, obj)
    collected: list[tuple] = []
    seen_keys: set[tuple] = set()
    chunk_end = anchor
    earliest_checked = anchor
    chunks_checked = 0
    last_src: dict[str, Any] = {}
    any_segs = False

    while len(collected) < last_n and chunks_checked < max_chunks:
        chunk_start = chunk_end - timeutil.MAX_WINDOW
        segs, src = _load(part, cls, attr, obj, chunk_start, chunk_end)
        last_src = src
        earliest_checked = chunk_start
        chunks_checked += 1
        if segs:
            any_segs = True
            new_in_chunk = series.changes(segs, chunk_start, chunk_end)
            for item in new_in_chunk:
                if item not in seen_keys:
                    seen_keys.add(item)
                    collected.append(item)
            if not new_in_chunk:
                # Constant value in this 2h window; jump back to the previous point before it.
                jumped = _newest_point_before(sid, chunk_start - timedelta(seconds=1))
                if jumped is None:
                    break
                chunk_end = jumped + timedelta(seconds=1)
            else:
                chunk_end = chunk_start
        else:
            # Jump over idle archive gap directly to the previous archived point (1 HTTP call).
            jumped = _newest_point_before(sid, chunk_start - timedelta(seconds=1))
            if jumped is None:
                break
            chunk_end = jumped + timedelta(seconds=1)

    collected.sort(key=lambda x: x[0])
    limit_reached = len(collected) < last_n and chunks_checked >= max_chunks
    return collected, earliest_checked, anchor, any_segs, last_src, limit_reached


def _series_reply(
    partition: str,
    cls: str,
    attr: str,
    obj: str,
    start: str,
    end: str,
    tz: str,
    limit: int = MAX_SEGMENTS,
) -> dict[str, Any]:
    cap = max(1, min(int(limit), MAX_SEGMENTS_HARD))
    a, b = _window(start, end, tz)
    segs, src = _load(partition, cls, attr, obj, a, b)
    truncated = len(segs) > cap
    caveats: list[dict[str, str]] = []
    if truncated:
        caveats.append({
            "kind": "truncated",
            "why": (
                f"Showing the first {cap} of {len(segs)} archived segments; "
                f"narrow the window or increase limit (up to {MAX_SEGMENTS_HARD})."
            ),
        })
    r: dict[str, Any] = {
        "partition": partition,
        "available": bool(segs),
        "total_segments": len(segs),
        "truncated": truncated,
        "segments": [
            {
                "value": s.value,
                "first_published": timeutil.describe(s.start),
                "last_published": timeutil.describe(s.end),
            }
            for s in segs[:cap]
        ],
        **src,
    }
    if not segs:
        r.update(
            reason="no_data",
            detail=(
                "no archived values for this exact series in this window; "
                "other names may hold the information"
            ),
        )
    return envelope(r, vocabulary="is.generic", caveats=caveats)


__all__ = [
    "_collect_last_n_changes",
    "_filtered",
    "_load",
    "_mode_at",
    "_newest_point_before",
    "_object_name",
    "_parse_past_instant",
    "_published",
    "_series_reply",
    "_state_at",
    "_state_at_summary",
    "_window",
    "envelope",
]
