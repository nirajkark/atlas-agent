"""Discovery and generic raw-series MCP tools for `tdaq_is_archive` (7 tools)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tdaq_contracts import EffectClass

from .. import catalog, pbeast, timeutil, validation
from ..errors import PBeastError
from ._common import MAX_SEGMENTS, _filtered, _series_reply, _window, envelope


def register(tool: Callable[..., Any]) -> dict[str, Callable[..., Any]]:
    """Register the 7 discovery & raw-series tools using the given `read_only_tool` decorator."""

    @tool(effect=EffectClass.READ)
    def pbeast_health(list_servers: bool = False) -> dict:
        """Check whether the P-BEAST archive service is reachable and healthy."""
        h = pbeast.health()
        r: dict[str, Any] = {"available": True, "healthy": h.get("healthy")}
        if list_servers:
            r["servers"] = [s.get("name") for s in h.get("servers", [])]
        return envelope(r)

    @tool(effect=EffectClass.READ)
    def list_partitions(name_contains: str = "") -> dict:
        """List partitions archived in P-BEAST (optionally filtered by substring)."""
        return envelope(_filtered(pbeast.partitions(), name_contains), vocabulary="is.generic")

    @tool(effect=EffectClass.READ)
    def list_classes(partition: str, name_contains: str = "") -> dict:
        """List IS classes archived in P-BEAST for a partition (matched case-insensitively)."""
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        return envelope(
            {"partition": part, **_filtered(pbeast.classes(part), name_contains)},
            vocabulary="is.generic",
        )

    @tool(effect=EffectClass.READ)
    def list_attributes(partition: str, is_class: str, name_contains: str = "") -> dict:
        """List attributes archived for an IS class in a partition (matched case-insensitively)."""
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        cls, err = validation.resolve_class(part, is_class)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert cls is not None
        return envelope(
            {
                "partition": part,
                "is_class": cls,
                **_filtered(pbeast.attributes(part, cls), name_contains),
            },
            vocabulary="is.generic",
        )

    @tool(effect=EffectClass.READ_HEAVY)
    def list_objects(
        partition: str,
        is_class: str,
        attribute: str,
        start: str,
        end: str,
        timezone: str = "",
        name_contains: str = "",
    ) -> dict:
        """List IS objects updated in `[start, end]` (max 2h)."""
        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        cls, err = validation.resolve_class(part, is_class)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert cls is not None
        attr, err = validation.validate_required_arg(attribute, "attribute")
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert attr is not None
        a, b = _window(start, end, timezone)
        names = pbeast.objects(part, cls, attr, timeutil.to_seconds(a), timeutil.to_seconds(b))
        return envelope(
            {
                "partition": part,
                "is_class": cls,
                "attribute": attr,
                **_filtered(names, name_contains),
                "from": timeutil.describe(a),
                "to": timeutil.describe(b),
            },
            vocabulary="is.generic",
        )

    @tool(effect=EffectClass.READ)
    def list_known_series(name_contains: str = "") -> dict:
        """List named series accepted by `get_series(name=...)` (class, attribute, object)."""
        needle = (name_contains or "").strip().lower()
        found: dict[str, dict[str, str]] = {
            k: {"is_class": c, "attribute": a, "object": o}
            for k, (c, a, o) in catalog.SERIES.items()
            if needle in k
        }
        found.update({
            k: {"partition": p, "is_class": c, "attribute": a, "object": o, "meaning": m}
            for k, (p, c, a, o, m) in catalog.CONDITIONS.items()
            if needle in k
        })
        return envelope(
            {
                "available": True,
                "series": found,
                "note": "Entries with a fixed partition (LHC/OLC) are read from that partition.",
            },
            vocabulary="is.generic",
        )

    @tool(effect=EffectClass.READ)
    def get_series(
        partition: str,
        start: str,
        end: str,
        timezone: str = "",
        name: str = "",
        is_class: str = "",
        attribute: str = "",
        object_name: str = "",
        limit: int = MAX_SEGMENTS,
    ) -> dict:
        """Raw archived values of one series in `[start, end]` (at most 2 h, up to `limit` = 500
        points): either a named series from `list_known_series` (`name`) or any IS attribute
        (`is_class`, `attribute`, `object_name`).
        """
        sname = (name or "").strip()
        if sname:
            if sname in catalog.CONDITIONS:
                fixed_part, c, a, o, meaning = catalog.CONDITIONS[sname]
                r = _series_reply(fixed_part, c, a, o, start, end, timezone, limit)
                r["meaning"] = meaning
                if (
                    partition
                    and partition.strip()
                    and partition.strip().lower() != fixed_part.lower()
                ):
                    r["note"] = f"{sname} is archived in partition {fixed_part}, not {partition}"
                return r
            if sname not in catalog.SERIES:
                raise PBeastError(
                    "unknown_series",
                    f"{sname!r} is not one of {sorted([*catalog.SERIES, *catalog.CONDITIONS])}",
                )
            part, err = validation.resolve_partition(partition)
            if err is not None:
                return envelope(err, vocabulary="is.generic")
            assert part is not None
            return _series_reply(part, *catalog.series(sname, part), start, end, timezone, limit)

        part, err = validation.resolve_partition(partition)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert part is not None
        cls, err = validation.resolve_class(part, is_class)
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert cls is not None
        attr, err = validation.validate_required_arg(attribute, "attribute")
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert attr is not None
        obj, err = validation.validate_required_arg(object_name, "object_name")
        if err is not None:
            return envelope(err, vocabulary="is.generic")
        assert obj is not None
        return _series_reply(part, cls, attr, obj, start, end, timezone, limit)

    return {
        "pbeast_health": pbeast_health,
        "list_partitions": list_partitions,
        "list_classes": list_classes,
        "list_attributes": list_attributes,
        "list_objects": list_objects,
        "list_known_series": list_known_series,
        "get_series": get_series,
    }
