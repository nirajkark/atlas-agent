"""Lazy environment configuration helpers and safe HTTP URL validation/redaction."""

from __future__ import annotations

import math
import os
import re
from urllib.parse import urlsplit, urlunsplit

_BAD_URL_CHARS = re.compile(r"[\s\x00-\x1f\x7f]")
_USERINFO_FALLBACK = re.compile(r"(^[a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@")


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


def redact_url_userinfo(url: str) -> str:
    """Strip any embedded `user[:pass]@` credentials from a URL before logging or error reporting."""
    if not isinstance(url, str) or not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return _USERINFO_FALLBACK.sub(r"\1", url)
    if "@" not in parts.netloc:
        return url
    _, hostport = parts.netloc.rsplit("@", 1)
    return urlunsplit((parts.scheme, hostport, parts.path, parts.query, parts.fragment))


def validate_http_url(
    url: str,
    *,
    allow_http: bool = True,
    allow_https: bool = True,
) -> str:
    """Validate that `url` is an HTTP(S) URL with an allowed scheme and non-empty host.

    Raises `ValueError` (with any userinfo redacted) on invalid input.
    """
    if not allow_http and not allow_https:
        raise ValueError("At least one of allow_http or allow_https must be True")
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL must be a non-empty string")

    cleaned = url.strip()
    safe_display = redact_url_userinfo(cleaned)
    if _BAD_URL_CHARS.search(cleaned):
        raise ValueError(f"URL contains whitespace or control characters: {safe_display!r}")

    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise ValueError(f"Malformed URL {safe_display!r}: {exc}") from exc

    allowed: set[str] = set()
    if allow_http:
        allowed.add("http")
    if allow_https:
        allowed.add("https")

    scheme = parts.scheme.lower()
    if scheme not in allowed:
        allowed_str = "/".join(sorted(allowed))
        raise ValueError(
            f"Unsupported URL scheme {parts.scheme!r} in {safe_display!r} (expected {allowed_str})"
        )
    if not parts.netloc or not parts.hostname:
        raise ValueError(f"URL is missing a hostname: {safe_display!r}")

    try:
        _ = parts.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in URL {safe_display!r}: {exc}") from exc

    return cleaned
