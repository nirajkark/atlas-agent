"""Lazy configuration helpers for the archived IS (P-BEAST) service."""

from __future__ import annotations

from pathlib import Path

from tdaq_runtime.core.config import env_str, redact_url_userinfo, validate_http_url
from tdaq_runtime.core.formatting import ROOT_CONTROLLER as _RUNTIME_ROOT_CONTROLLER
from tdaq_runtime.core.formatting import root_controller as _runtime_root_controller

DEFAULT_PBEAST_URL = "https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api"

# The top run controller is not called RootController everywhere: in partition `initial` it is
# DefaultRootController.
ROOT_CONTROLLER: dict[str, str] = dict(_RUNTIME_ROOT_CONTROLLER)

_BUNDLED_CA_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "certs" / "cern-ca.pem",
    Path(__file__).resolve().parent / "certs" / "cern-ca.pem",
)


def pbeast_url() -> str:
    """Return the validated P-BEAST base URL from `PBEAST_URL` (read lazily, no trailing slash)."""
    raw = env_str("PBEAST_URL", DEFAULT_PBEAST_URL)
    return validate_http_url(raw).rstrip("/")


def pbeast_ca_bundle() -> str | None:
    """Return the CA bundle path from `PBEAST_CA_BUNDLE`, or the bundled CERN CA if present."""
    override = env_str("PBEAST_CA_BUNDLE")
    if override:
        return override
    for candidate in _BUNDLED_CA_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return None


def root_controller(partition: str) -> str:
    """Return the top run controller name for `partition` (without the `RunCtrl.` prefix)."""
    return _runtime_root_controller(partition, overrides=ROOT_CONTROLLER)


__all__ = [
    "DEFAULT_PBEAST_URL",
    "ROOT_CONTROLLER",
    "env_str",
    "pbeast_ca_bundle",
    "pbeast_url",
    "redact_url_userinfo",
    "root_controller",
    "validate_http_url",
]
