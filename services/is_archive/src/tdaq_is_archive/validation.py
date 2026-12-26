"""Input validation for `tdaq_is_archive` (P-BEAST): cached partition & class checks.

Uses a 300-second TTL cache for `getPartitionNames` and `getClassNames` so repeated tool calls
stay fast while refusing invalid, empty, or placeholder names before querying `readSeries`.
Applies `strip_possessive` normalization and attaches `closest_matches` suggestions on typos
while keeping `available=False` strict.
"""

from __future__ import annotations

import threading
import time

from tdaq_runtime.core import normalization
from tdaq_runtime.core import validation as runtime_val

from . import pbeast

CACHE_TTL_SECONDS = 300.0

_LOCK = threading.Lock()
_PARTITIONS_CACHE: tuple[float, list[str]] | None = None
_CLASSES_CACHE: dict[str, tuple[float, list[str]]] = {}


def clear_cache() -> None:
    """Clear cached partition/class lists (for tests or explicit refresh)."""
    global _PARTITIONS_CACHE
    with _LOCK:
        _PARTITIONS_CACHE = None
        _CLASSES_CACHE.clear()


def _get_partitions() -> list[str]:
    global _PARTITIONS_CACHE
    now = time.monotonic()
    with _LOCK:
        if _PARTITIONS_CACHE is not None and now - _PARTITIONS_CACHE[0] < CACHE_TTL_SECONDS:
            return _PARTITIONS_CACHE[1]
    names = pbeast.partitions()
    with _LOCK:
        _PARTITIONS_CACHE = (now, names)
    return names


def _get_classes(partition: str) -> list[str]:
    now = time.monotonic()
    with _LOCK:
        entry = _CLASSES_CACHE.get(partition)
        if entry is not None and now - entry[0] < CACHE_TTL_SECONDS:
            return entry[1]
    names = pbeast.classes(partition)
    with _LOCK:
        _CLASSES_CACHE[partition] = (now, names)
    return names


def _match_with_suggestions(
    requested: object,
    valid_names: list[str],
    kind: str,
    *,
    extra: dict | None = None,
) -> tuple[str | None, dict | None]:
    normalized = normalization.strip_possessive(requested) if isinstance(requested, str) else requested
    canonical, err = runtime_val.match_against_list(normalized, valid_names, kind, extra=extra)
    if err is not None:
        if isinstance(normalized, str) and err.get("reason") == f"invalid_{kind}":
            suggestions = normalization.closest_matches(normalized, valid_names)
            if suggestions:
                err["suggestions"] = suggestions
        return None, err
    return canonical, None


def resolve_partition(partition: str) -> tuple[str | None, dict | None]:
    """Validate `partition` against P-BEAST's real partition list, ignoring case."""
    real = _get_partitions()
    return _match_with_suggestions(partition, real, "partition")


def resolve_class(partition: str, is_class: str) -> tuple[str | None, dict | None]:
    """Validate `is_class` against P-BEAST's real class list for `partition`, ignoring case."""
    real = _get_classes(partition)
    return _match_with_suggestions(is_class, real, "class", extra={"partition": partition})


def validate_required_arg(value: object, field_name: str) -> tuple[str | None, dict | None]:
    """Ensure a required string argument is non-empty and not a dummy placeholder."""
    return runtime_val.validate_required_arg(value, field_name)
