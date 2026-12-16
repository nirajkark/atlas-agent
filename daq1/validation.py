"""Input validation for DAQ-1 (Webis / IS): case-insensitive partition and server checks."""

from __future__ import annotations

from tdaq_common import validation as common_val

import webis

NOT_IN_IS = "partition_not_in_is"


def resolve_partition(partition: str) -> tuple[str | None, dict | None]:
    """Validate `partition` against live Webis partitions (ignoring case).

    Returns `(canonical_partition, None)` on match, or `(None, error_dict)` listing real partitions.
    """
    cleaned, err = common_val.validate_required_arg(partition, "partition")
    if err is not None:
        try:
            real = webis.list_partitions()
            return common_val.match_against_list(partition, real, "partition")
        except webis.WebisError:
            return None, err

    real = webis.list_partitions()
    part, err = common_val.match_against_list(cleaned, real, "partition")
    if err is not None and err["reason"] == "invalid_partition":
        # A real-looking name that Webis does not list: the partition is not present in IS now.
        # That is a valid answer for status questions (the Run Status page shows "not running"),
        # so it gets its own reason instead of "invalid".
        err = {
            **err,
            "reason": NOT_IN_IS,
            "requested": cleaned,
            "detail": (f"Partition {cleaned!r} is not present in IS (Webis) now. If the name looks "
                       "misspelled, ask the user which of available_partitions they mean."),
        }
    return part, err


def resolve_server(partition: str, server: str) -> tuple[str | None, dict | None]:
    """Validate `server` against live IS servers in `partition` (ignoring case).

    Empty/missing server returns an explicit error listing the available servers in `partition`.
    """
    srv_list = webis.list_servers(partition)
    names = [s["name"] for s in srv_list if isinstance(s, dict) and s.get("name")]
    return common_val.match_against_list(
        server,
        names,
        "server",
        extra={"partition": partition},
    )


def validate_object_name(object_name: str, server: str) -> tuple[str | None, dict | None]:
    """Validate non-empty, non-placeholder object name and strip redundant `<server>.` prefix."""
    cleaned, err = common_val.validate_required_arg(object_name, "object_name")
    if err is not None:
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
    return cleaned, None
