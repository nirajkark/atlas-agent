"""Errors shared by the DAQ-2 modules."""

from typing import Literal

ErrorCode = Literal[
    "bad_request", "auth_required", "forbidden", "not_found", "server_error", "unavailable",
    "timeout", "unreachable", "bad_ca_bundle", "bad_response", "bad_name", "ambiguous_series",
    "bad_time", "timezone_required", "bad_timezone", "ambiguous_time", "conflicting_timezone",
    "bad_window", "future_time", "window_too_large", "not_recorded", "no_data",
    "not_archived_yet", "too_many_objects", "unknown_series", "unknown_counter", "unknown_rate",
    "unknown_metric", "no_active_run", "no_active_channels",
]


class PBeastError(Exception):
    """The requested data could not be delivered. `code` is machine-readable.

    An error is never a state: callers must report it, not turn it into "not running".
    """

    def __init__(self, code: ErrorCode | str, detail: str, source: str | None = None):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail, self.source = code, detail, source

    def as_dict(self) -> dict:
        r = {"available": False, "reason": self.code, "detail": self.detail}
        if self.source:
            r["source"] = self.source
        return r
