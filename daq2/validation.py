"""Input validation for DAQ-2 (P-BEAST): case-insensitive partition and class checks.

Uses a short-TTL cache for `getPartitionNames` and `getClassNames` so repeated tool calls stay
fast while refusing invalid, empty, or placeholder names before querying `readSeries`.
"""

from __future__ import annotations

import threading
import time

from tdaq_common import validation as common_val

import pbeast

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


def resolve_partition(partition: str) -> tuple[str | None, dict | None]:
    """Validate `partition` against P-BEAST's real partition list, ignoring case."""
    real = _get_partitions()
    return common_val.match_against_list(partition, real, "partition")


def resolve_class(partition: str, is_class: str) -> tuple[str | None, dict | None]:
    """Validate `is_class` against P-BEAST's real class list for `partition`, ignoring case."""
    real = _get_classes(partition)
    return common_val.match_against_list(
        is_class,
        real,
        "class",
        extra={"partition": partition},
    )


def validate_required_arg(value: object, field_name: str) -> tuple[str | None, dict | None]:
    return common_val.validate_required_arg(value, field_name)
