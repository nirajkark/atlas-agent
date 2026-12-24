"""Error types shared by the `tdaq_is_archive` modules."""

from __future__ import annotations

from typing import Literal

ErrorCode = Literal[
    "bad_request",
    "auth_required",
    "forbidden",
    "not_found",
    "server_error",
    "unavailable",
    "timeout",
    "unreachable",
    "bad_ca_bundle",
    "bad_response",
    "bad_name",
    "ambiguous_series",
    "bad_time",
    "timezone_required",
    "bad_timezone",
    "ambiguous_time",
    "conflicting_timezone",
    "bad_window",
    "future_time",
    "window_too_large",
    "no_data",
    "too_many_objects",
    "unknown_series",
    "unknown_counter",
    "unknown_rate",
    "no_active_run",
]


class PBeastError(Exception):
    """The requested archived data could not be delivered (`code` is machine-readable).

    An error is never a state: callers must report it, never turn it into "not running".
    """

    def __init__(
        self,
        code: ErrorCode | str,
        detail: str,
        source: str | None = None,
        *,
        http_status: int | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.source = source
        self.http_status = http_status

    def as_dict(self) -> dict:
        r: dict = {"available": False, "tier": 2, "reason": self.code, "detail": self.detail}
        if self.http_status is not None:
            r["http_status"] = self.http_status
        if self.source:
            r["source"] = self.source
        return r
