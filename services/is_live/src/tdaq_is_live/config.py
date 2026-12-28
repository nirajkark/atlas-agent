"""Lazy runtime configuration for the live IS (Webis) service."""

from __future__ import annotations

from tdaq_runtime.core.config import (
    env_float,
    env_str,
    redact_url_userinfo,
    validate_http_url,
)
from tdaq_runtime.core.formatting import ROOT_CONTROLLER as _RUNTIME_ROOT_CONTROLLER
from tdaq_runtime.core.formatting import root_controller as _runtime_root_controller

DEFAULT_WEBIS_URL = "http://127.0.0.1:8080"
DEFAULT_WEBIS_TZ = "Europe/Zurich"
DEFAULT_WEBIS_TIMEOUT = 15.0
MIN_LIST_OBJECTS_TIMEOUT = 20.0

# The top run controller is not called RootController everywhere: in partition `initial` it is
# DefaultRootController (verified against live IS / P-BEAST).
ROOT_CONTROLLER: dict[str, str] = dict(_RUNTIME_ROOT_CONTROLLER)


def webis_url() -> str:
    """Resolve and validate the Webis base URL lazily from `WEBIS_URL`."""
    raw = env_str("WEBIS_URL", DEFAULT_WEBIS_URL)
    return validate_http_url(raw).rstrip("/")


def webis_tz() -> str:
    """Resolve the Webis host timezone lazily from `WEBIS_TZ`."""
    return env_str("WEBIS_TZ", DEFAULT_WEBIS_TZ)


def webis_timeout() -> float:
    """Resolve the default Webis HTTP timeout lazily from `WEBIS_TIMEOUT`."""
    return env_float("WEBIS_TIMEOUT", DEFAULT_WEBIS_TIMEOUT, min_value=0.1)


def list_objects_timeout() -> float:
    """Timeout for `list_objects` calls (at least 20 s for large IS servers)."""
    return max(MIN_LIST_OBJECTS_TIMEOUT, webis_timeout())


def root_controller(partition: str) -> str:
    """Name of the top run controller for `partition`, without the `RunCtrl.` prefix."""
    return _runtime_root_controller(partition, overrides=ROOT_CONTROLLER)


__all__ = [
    "DEFAULT_WEBIS_TIMEOUT",
    "DEFAULT_WEBIS_TZ",
    "DEFAULT_WEBIS_URL",
    "MIN_LIST_OBJECTS_TIMEOUT",
    "ROOT_CONTROLLER",
    "list_objects_timeout",
    "redact_url_userinfo",
    "root_controller",
    "validate_http_url",
    "webis_timeout",
    "webis_tz",
    "webis_url",
]
