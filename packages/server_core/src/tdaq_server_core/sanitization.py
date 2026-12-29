"""Deterministic Stage 3A payload sanitization for Process 1 MCP servers.

Pure, zero-LLM, non-mutating redaction and Unicode scrubbing applied before tool
responses are truncated, validated, logged, or returned over MCP:

- Recursive sensitive-key redaction (case-insensitive exact keys and suffixes)
- Value-level credential scrubbing (URL userinfo, Bearer/Basic auth headers,
  PEM private keys, named long CLI flags, inline `KEY=VALUE` assignments, JWTs,
  and high-confidence token prefixes)
- Telemetry Unicode scrubbing (BiDi overrides/isolates, Unicode Tag-block
  smuggling chars, zero-width chars, and non-whitespace C0/C1 control chars)

Strictly free of guardrails, agent runtime, LLM SDKs, `fastmcp`, and `readline`.
"""

from __future__ import annotations

import re
from typing import Any

from tdaq_contracts import redact_url_userinfo

REDACTED = "[REDACTED]"
REDACTED_FIELD = "[REDACTED: sensitive field]"
REDACTED_PRIVATE_KEY = "[REDACTED: private key]"

SENSITIVE_EXACT_KEYS: frozenset[str] = frozenset({
    "environment",
    "env_vars",
    "credentials",
    "credential",
    "cookie",
    "cookies",
    "authorization",
    "private_key",
    "access_key",
    "secret_key",
    "session_token",
    "auth_token",
    "bearer_token",
    "api_key",
    "apikey",
    "passwd",
    "password",
    "secret",
    "token",
})

SENSITIVE_KEY_SUFFIXES: tuple[str, ...] = (
    "_password",
    "_passwd",
    "_secret",
    "_token",
    "_api_key",
    "_apikey",
    "_private_key",
    "_access_key",
    "_secret_key",
    "_credential",
    "_credentials",
    "_cookie",
    "_cookies",
    "_auth",
)

# Standalone long CLI flags whose following argv item is a credential value.
# Short operational flags such as `-p` (ATLAS partition), `-s`, `-t`, `-m`, `-w`
# are explicitly excluded.
_SENSITIVE_CLI_FLAGS: frozenset[str] = frozenset({
    "--token",
    "--password",
    "--passwd",
    "--secret",
    "--api-key",
    "--apikey",
    "--auth-token",
    "--access-token",
    "--bearer-token",
    "--private-key",
    "--client-secret",
    "--secret-key",
    "--access-key",
})

# Invisible, directional, Tag-block smuggling, and non-whitespace C0/C1 control chars.
# Preserves \t (\x09), \n (\x0a), \r (\x0d), printable ASCII, and scientific symbols.
_UNSAFE_UNICODE_RE = re.compile(
    "["
    "\x00-\x08"
    "\x0b\x0c"
    "\x0e-\x1f"
    "\x7f-\x9f"
    "\u061c"
    "\u200b-\u200f"
    "\u202a-\u202e"
    "\u2060"
    "\u2066-\u2069"
    "\ufeff"
    "\U000e0000-\U000e007f"
    "]+"
)

_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.IGNORECASE,
)

# Match URLs whose authority component contains `@` (userinfo).
_URL_WITH_USERINFO_RE = re.compile(
    r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s/?#\"'<>]+@[^\s\"'<>]+"
)

# Bearer <token> (anywhere) and Basic <base64> (either after Authorization: or
# when the token looks like base64 rather than a plain English word).
_BEARER_RE = re.compile(
    r"\b(Bearer)[ \t]+(?!\[REDACTED\])([A-Za-z0-9._~+/=-]{4,})",
    re.IGNORECASE,
)
_AUTH_BASIC_RE = re.compile(
    r"(\bAuthorization[ \t]*[:=][ \t]*Basic)[ \t]+(?!\[REDACTED\])([A-Za-z0-9+/=_-]{4,})",
    re.IGNORECASE,
)
_STANDALONE_BASIC_RE = re.compile(
    r"\b(Basic)[ \t]+(?!\[REDACTED\])([A-Za-z0-9+/]{4,}={0,2})(?![A-Za-z0-9+/=])",
    re.IGNORECASE,
)
_PLAIN_WORD_RE = re.compile(r"^(?:[a-z]+|[A-Z][a-z]+)$")

# Long CLI credential flags with `=` or whitespace separator.
_CLI_FLAG_NAMES = "|".join(
    sorted((flag.lstrip("-") for flag in _SENSITIVE_CLI_FLAGS), key=len, reverse=True)
)
_CLI_FLAG_EQ_RE = re.compile(
    rf"(?<!\S)(--(?:{_CLI_FLAG_NAMES}))="
    r"(?!\[REDACTED\])(?:\"[^\"]*\"|'[^']*'|[^\s'\"&;)\]}]+)",
    re.IGNORECASE,
)
_CLI_FLAG_SPACE_RE = re.compile(
    rf"(?<!\S)(--(?:{_CLI_FLAG_NAMES}))([ \t]+)"
    r"(?!\[REDACTED\])(?!--)(?:\"[^\"]+\"|'[^']+'|[^\s'\"&;)\]}]+)",
    re.IGNORECASE,
)

# Inline KEY=VALUE secret assignments in free text or log lines.
_INLINE_SECRET_KEY_SUFFIXES = (
    "PASSWORD|PASSWD|API_KEY|APIKEY|SECRET_KEY|SECRET|ACCESS_KEY|PRIVATE_KEY|"
    "AUTH_TOKEN|SESSION_TOKEN|BEARER_TOKEN|TOKEN|CREDENTIAL|CREDENTIALS"
)
_INLINE_KV_RE = re.compile(
    rf"(?<![A-Za-z0-9_-])((?:[A-Za-z0-9]+_)*(?:{_INLINE_SECRET_KEY_SUFFIXES}))="
    r"(?!\[REDACTED\])(?:\"[^\"]+\"|'[^']+'|[^\s'\",&;)\]}]+)",
    re.IGNORECASE,
)

# High-confidence standalone tokens (JWTs and well-known vendor prefixes).
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"gh[po]_[A-Za-z0-9]{10,}"
    r"|github_pat_[A-Za-z0-9_]{10,}"
    r"|glpat-[A-Za-z0-9_-]{10,}"
    r"|xox[bp]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r")\b"
)


def is_sensitive_key(key: str) -> bool:
    """Return True if a dictionary key name indicates a secret or credential container."""
    if not isinstance(key, str):
        return False
    normalized = key.strip().lower().replace("-", "_")
    if not normalized:
        return False
    if normalized in SENSITIVE_EXACT_KEYS:
        return True
    return normalized.endswith(SENSITIVE_KEY_SUFFIXES)


def _redact_standalone_basic(match: re.Match[str]) -> str:
    scheme, token = match.group(1), match.group(2)
    if _PLAIN_WORD_RE.fullmatch(token):
        return match.group(0)
    return f"{scheme} {REDACTED}"


def scrub_text(text: str) -> str:
    """Strip unsafe telemetry Unicode/control chars and redact inline credentials."""
    if not isinstance(text, str) or not text:
        return text

    cleaned = _UNSAFE_UNICODE_RE.sub("", text)
    cleaned = _PEM_PRIVATE_KEY_RE.sub(REDACTED_PRIVATE_KEY, cleaned)
    cleaned = _URL_WITH_USERINFO_RE.sub(lambda m: redact_url_userinfo(m.group(0)), cleaned)
    cleaned = _AUTH_BASIC_RE.sub(rf"\1 {REDACTED}", cleaned)
    cleaned = _BEARER_RE.sub(rf"\1 {REDACTED}", cleaned)
    cleaned = _STANDALONE_BASIC_RE.sub(_redact_standalone_basic, cleaned)
    cleaned = _CLI_FLAG_EQ_RE.sub(rf"\1={REDACTED}", cleaned)
    cleaned = _CLI_FLAG_SPACE_RE.sub(rf"\1\2{REDACTED}", cleaned)
    cleaned = _INLINE_KV_RE.sub(rf"\1={REDACTED}", cleaned)
    cleaned = _JWT_RE.sub(REDACTED, cleaned)
    cleaned = _KNOWN_TOKEN_RE.sub(REDACTED, cleaned)
    return cleaned


def _sanitize_sequence(items: list[Any] | tuple[Any, ...]) -> list[Any]:
    out: list[Any] = []
    redact_next = False
    for item in items:
        if redact_next:
            redact_next = False
            if isinstance(item, str) and not item.startswith("--"):
                out.append(REDACTED)
                continue
        if isinstance(item, str):
            scrubbed = scrub_text(item)
            out.append(scrubbed)
            if scrubbed.strip().lower() in _SENSITIVE_CLI_FLAGS:
                redact_next = True
        else:
            out.append(sanitize_payload(item))
    return out


def sanitize_payload(value: Any) -> Any:
    """Recursively sanitize a tool payload without mutating caller objects.

    Redacts sensitive dictionary keys, scrubs credentials and unsafe Unicode
    from all string values (including CLI argv lists), and preserves scalar
    non-string primitives (`int`, `float`, `bool`, `None`) untouched.
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and is_sensitive_key(k):
                out[k] = REDACTED_FIELD
            else:
                out[k] = sanitize_payload(v)
        return out
    if isinstance(value, list):
        return _sanitize_sequence(value)
    if isinstance(value, tuple):
        return tuple(_sanitize_sequence(value))
    return value


__all__ = [
    "REDACTED",
    "REDACTED_FIELD",
    "REDACTED_PRIVATE_KEY",
    "SENSITIVE_EXACT_KEYS",
    "SENSITIVE_KEY_SUFFIXES",
    "is_sensitive_key",
    "sanitize_payload",
    "scrub_text",
]
