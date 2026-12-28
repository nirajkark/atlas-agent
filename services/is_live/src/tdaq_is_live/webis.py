"""Minimal read-only HTTP client for Webis (ATLAS Information Service over HTTP).

URL scheme:
    /info/current                                                  -> list of partition names
    /info/current/<partition>/is                                   -> list of IS servers
    /info/current/<partition>/is/<server>                          -> list of IS objects
    /info/current/<partition>/is/<server>/<server>.<object>        -> single IS object

Every GET request uses `?format=json`, is strictly read-only (`follow_redirects=False`),
redacts any URL userinfo before recording or error reporting, and records its URL via
`tdaq_server_core.execution.record_query("webis", ...)` so CLI `-v` mode can display it.
"""

from __future__ import annotations

import re
import threading
from urllib.parse import quote

import httpx

from tdaq_server_core.config import redact_url_userinfo
from tdaq_server_core.execution import record_query

from . import config

_ORIG_HTTPX_GET = httpx.get
_POOL_LOCK = threading.Lock()
_POOLED_CLIENT: httpx.Client | None = None
_INLINE_USERINFO = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s'\"]+@")


def _redact_text(text: str, raw_url: str = "", safe_url: str = "") -> str:
    if not isinstance(text, str) or not text:
        return text
    cleaned = text.replace(raw_url, safe_url) if raw_url and safe_url and raw_url != safe_url else text
    return _INLINE_USERINFO.sub(r"\1", cleaned)


def webis_url() -> str:
    """Resolve and validate the Webis base URL lazily via `config.webis_url()`."""
    return config.webis_url()


def _shared_client() -> httpx.Client:
    global _POOLED_CLIENT
    with _POOL_LOCK:
        if _POOLED_CLIENT is None or _POOLED_CLIENT.is_closed:
            _POOLED_CLIENT = httpx.Client(
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
                follow_redirects=False,
            )
        return _POOLED_CLIENT


class WebisError(Exception):
    """Webis could not deliver the requested data. `code` is machine-readable."""

    def __init__(self, code: str, description: str, url: str):
        safe_url = redact_url_userinfo(url)
        safe_description = _redact_text(description, url, safe_url)
        super().__init__(f"{code}: {safe_description} ({safe_url})")
        self.code = code
        self.description = safe_description
        self.url = safe_url


def _seg(value: str, what: str) -> str:
    """Validate and URL-encode a single Webis path segment (no path traversal or control chars)."""
    base = webis_url()
    if not isinstance(value, str) or not value or value in (".", ".."):
        raise WebisError("invalid_name", f"invalid {what}: {value!r}", base)
    if any(ch in value for ch in ("/", "\\", "\x00", "\r", "\n", "?", "#")):
        raise WebisError(
            "invalid_name",
            f"{what} must not contain path separators or control chars: {value!r}",
            base,
        )
    return quote(value, safe=":.-_")


def object_url(partition: str, server: str, obj: str) -> str:
    """Build the validated Webis URL for `<server>.<obj>` in `partition`."""
    p, s = _seg(partition, "partition"), _seg(server, "server")
    _seg(obj, "object")
    o = _seg(f"{server}.{obj}", "object")
    return f"{webis_url()}/info/current/{p}/is/{s}/{o}"


def parse_object(raw: list) -> dict:
    """Turn Webis's JSON array format into a dict indexed by attribute name."""
    if not isinstance(raw, list) or len(raw) < 3:
        raise ValueError(f"unexpected Webis object format: {str(raw)[:200]}")
    try:
        name, is_type, updated, *attrs = raw
        return {
            "name": name,
            "type": is_type,
            "updated": updated,
            "attributes": {a["name"]: a["value"] for a in attrs if isinstance(a, dict)},
            "descriptions": {a["name"]: a.get("descr", "") for a in attrs if isinstance(a, dict)},
        }
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"malformed Webis attribute entry: {e}") from e


def _get_json(url: str, timeout: float):
    """GET a Webis URL as JSON. Raises WebisError on any network or HTTP failure."""
    safe_url = redact_url_userinfo(url)
    record_query("webis", f"{safe_url}?format=json")
    try:
        if httpx.get is _ORIG_HTTPX_GET:
            r = _shared_client().get(url, params={"format": "json"}, timeout=timeout)
        else:
            r = httpx.get(url, params={"format": "json"}, timeout=timeout)
    except httpx.HTTPError as e:
        raise WebisError("unreachable", f"cannot reach Webis: {e}", url) from e

    if r.status_code != 200:
        try:
            body = r.json()
            if isinstance(body, dict):
                raise WebisError(
                    str(body.get("error", f"http_{r.status_code}")),
                    str(body.get("error_description", r.text[:200])),
                    url,
                )
            raise WebisError(f"http_{r.status_code}", r.text[:200], url)
        except ValueError:
            raise WebisError(f"http_{r.status_code}", r.text[:200], url) from None

    try:
        return r.json()
    except ValueError as e:
        raise WebisError("bad_response", f"not JSON: {e}", url) from e


def _list_of(raw, kind: type, url: str) -> list:
    if not isinstance(raw, list) or not all(isinstance(x, kind) for x in raw):
        raise WebisError(
            "bad_response",
            f"expected a list of {kind.__name__}: {str(raw)[:200]}",
            url,
        )
    return raw


def list_partitions(timeout: float | None = None) -> list[str]:
    """Names of all partitions currently known to IS/IPC."""
    url = f"{webis_url()}/info/current"
    eff_timeout = config.webis_timeout() if timeout is None else timeout
    return _list_of(_get_json(url, eff_timeout), str, url)


def list_servers(partition: str, timeout: float | None = None) -> list[dict]:
    """IS servers of a partition: `[{name, owner, host, pid, time, ctime}, ...]`."""
    p = _seg(partition, "partition")
    url = f"{webis_url()}/info/current/{p}/is"
    eff_timeout = config.webis_timeout() if timeout is None else timeout
    return _list_of(_get_json(url, eff_timeout), dict, url)


def list_objects(partition: str, server: str, timeout: float | None = None) -> list[dict]:
    """Objects published in one IS server: `[{name, type, time}, ...]`."""
    p, s = _seg(partition, "partition"), _seg(server, "server")
    url = f"{webis_url()}/info/current/{p}/is/{s}"
    eff_timeout = config.list_objects_timeout() if timeout is None else timeout
    return _list_of(_get_json(url, eff_timeout), dict, url)


def get_object(partition: str, server: str, obj: str, timeout: float | None = None) -> dict:
    """Fetch one IS object. Raises WebisError on any failure."""
    url = object_url(partition, server, obj)
    eff_timeout = config.webis_timeout() if timeout is None else timeout
    raw = _get_json(url, eff_timeout)
    try:
        result = parse_object(raw)
    except ValueError as e:
        raise WebisError("bad_response", str(e), url) from e
    result["source"] = redact_url_userinfo(url)
    return result
