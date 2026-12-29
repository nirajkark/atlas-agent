"""Lazy environment configuration helpers and safe HTTP URL validation/redaction."""

from __future__ import annotations

import math
import os

from tdaq_contracts.urls import redact_url_userinfo, validate_http_url


def env_str(name: str, default: str = "") -> str:
    """Read an environment variable lazily, returning `default` when unset or blank."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip()


def env_float(
    name: str,
    default: float,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    """Read a finite float environment variable lazily, with optional range validation."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number, got {raw!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"Environment variable {name} must be finite, got {raw!r}")
    if min_value is not None and value < min_value:
        raise ValueError(
            f"Environment variable {name}={value} is below minimum {min_value}"
        )
    if max_value is not None and value > max_value:
        raise ValueError(
            f"Environment variable {name}={value} exceeds maximum {max_value}"
        )
    return value


__all__ = [
    "env_float",
    "env_str",
    "redact_url_userinfo",
    "validate_http_url",
]
