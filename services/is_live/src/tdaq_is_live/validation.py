"""Input validation for live IS (Webis): partition, server, and object name resolution."""

from __future__ import annotations

from tdaq_runtime.core.normalization import closest_matches, strip_possessive
from tdaq_runtime.core.validation import is_placeholder, match_against_list, validate_required_arg

from . import aliases, webis

NOT_IN_IS = "partition_not_in_is"
POSSIBLE_TYPO = "possible_typo"


def resolve_partition(partition: str) -> tuple[str | None, dict | None]:
    """Validate `partition` against live Webis partitions (ignoring case).

    Returns `(canonical_partition, None)` on match, or `(None, error_dict)` listing real partitions.
    Never synthesizes `available=True, running=False` for absent partitions.
    """
    normalized = strip_possessive(partition) if isinstance(partition, str) else partition
    cleaned, err = validate_required_arg(normalized, "partition")
    if err is not None or cleaned is None:
        try:
            real = webis.list_partitions()
            return match_against_list(normalized, real, "partition")
        except webis.WebisError:
            return None, err

    real = webis.list_partitions()
    part, err = match_against_list(cleaned, real, "partition")
    if err is not None and err["reason"] == "invalid_partition":
        suggestions = closest_matches(cleaned, real, max_distance=2)
        if suggestions:
            err = {
                "available": False,
                "reason": POSSIBLE_TYPO,
                "requested": cleaned,
                "suggestions": suggestions,
                "available_partitions": real[:50],
                "total_available": len(real),
                "truncated": len(real) > 50,
                "detail": (
                    f"Partition {cleaned!r} was not found in IS. "
                    f"Did you mean {', '.join(suggestions)}?"
                ),
            }
        else:
            err = {
                "available": False,
                "reason": NOT_IN_IS,
                "requested": cleaned,
                "available_partitions": real[:50],
                "total_available": len(real),
                "truncated": len(real) > 50,
                "detail": f"Partition {cleaned!r} is not currently present in IS (Webis).",
            }
    return part, err


def resolve_server(partition: str, server: str) -> tuple[str | None, dict | None]:
    """Validate `server` against live IS servers in `partition` (case-insensitive + aliases).

    Empty/missing server returns an explicit error listing the available servers in `partition`.
    """
    srv_list = webis.list_servers(partition)
    names = [s["name"] for s in srv_list if isinstance(s, dict) and s.get("name")]
    candidate = aliases.resolve_server_alias(server) if isinstance(server, str) else server
    return match_against_list(
        candidate,
        names,
        "server",
        extra={"partition": partition},
    )


def validate_object_name(object_name: str, server: str) -> tuple[str | None, dict | None]:
    """Validate non-empty, non-placeholder object name, strip `<server>.` prefix, and resolve aliases."""
    cleaned, err = validate_required_arg(object_name, "object_name")
    if err is not None or cleaned is None:
        return None, err
    prefix = server + "."
    if cleaned.lower().startswith(prefix.lower()):
        cleaned = cleaned[len(prefix):]
    if not cleaned:
        return None, {
            "available": False,
            "reason": "object_name_required",
            "detail": "Object name cannot be empty after server prefix. Ask the user to specify it.",
        }
    if is_placeholder(cleaned):
        return None, {
            "available": False,
            "reason": "invalid_object_name",
            "detail": (
                f"Refused placeholder value {cleaned!r} for 'object_name'. "
                "Ask the user for the real value."
            ),
        }
    return aliases.resolve_object_alias(server, cleaned), None
