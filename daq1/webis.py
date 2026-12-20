"""Minimal read-only HTTP client for Webis (ATLAS Information Service over HTTP).

URL scheme:
    /info/current                                                  -> list of partition names
    /info/current/<partition>/is                                   -> list of IS servers
    /info/current/<partition>/is/<server>                          -> list of IS objects
    /info/current/<partition>/is/<server>/<server>.<object>        -> single IS object

Every GET request uses `?format=json`, is strictly read-only, and records its URL via
`tdaq_common.servers.record_query("webis", ...)` so CLI `-v` mode can display it.
"""

from __future__ import annotations

import os
import threading
from urllib.parse import quote

import httpx
from tdaq_common import servers as common_servers

DEFAULT_WEBIS_URL = "http://127.0.0.1:8080"
_INITIAL_WEBIS_URL = os.environ.get("WEBIS_URL", DEFAULT_WEBIS_URL)
WEBIS_URL = _INITIAL_WEBIS_URL
DEFAULT_TIMEOUT = float(os.environ.get("WEBIS_TIMEOUT", "15.0"))
LIST_OBJECTS_TIMEOUT = max(20.0, DEFAULT_TIMEOUT)


def webis_url() -> str:
    """Resolve the Webis base URL lazily from `$WEBIS_URL` (honoring `webis.WEBIS_URL` overrides)."""
    if WEBIS_URL != _INITIAL_WEBIS_URL:
        return WEBIS_URL.rstrip("/")
    return os.environ.get("WEBIS_URL", DEFAULT_WEBIS_URL).rstrip("/")

_ORIG_HTTPX_GET = httpx.get
_POOL_LOCK = threading.Lock()
_POOLED_CLIENT: httpx.Client | None = None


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
        super().__init__(f"{code}: {description} ({url})")
        self.code = code
        self.description = description
        self.url = url


def _seg(value: str, what: str) -> str:
    """Validate and URL-encode a single Webis path segment (no path traversal or control chars)."""
    if not isinstance(value, str) or not value or value in (".", ".."):
        raise WebisError("invalid_name", f"invalid {what}: {value!r}", webis_url())
    if any(ch in value for ch in ("/", "\\", "\x00", "\r", "\n", "?", "#")):
        raise WebisError(
            "invalid_name",
            f"{what} must not contain path separators or control chars: {value!r}",
            webis_url(),
        )
    return quote(value, safe=":.-_")


def object_url(partition: str, server: str, obj: str) -> str:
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
    common_servers.record_query("webis", f"{url}?format=json")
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
    return _list_of(_get_json(url, DEFAULT_TIMEOUT if timeout is None else timeout), str, url)


def list_servers(partition: str, timeout: float | None = None) -> list[dict]:
    """IS servers of a partition: [{name, owner, host, pid, time, ctime}, ...]."""
    p = _seg(partition, "partition")
    url = f"{webis_url()}/info/current/{p}/is"
    return _list_of(_get_json(url, DEFAULT_TIMEOUT if timeout is None else timeout), dict, url)


def list_objects(partition: str, server: str, timeout: float | None = None) -> list[dict]:
    """Objects published in one IS server: [{name, type, time}, ...]."""
    p, s = _seg(partition, "partition"), _seg(server, "server")
    url = f"{webis_url()}/info/current/{p}/is/{s}"
    return _list_of(_get_json(url, LIST_OBJECTS_TIMEOUT if timeout is None else timeout), dict, url)


def get_object(partition: str, server: str, obj: str, timeout: float | None = None) -> dict:
    """Fetch one IS object. Raises WebisError on any failure."""
    url = object_url(partition, server, obj)
    raw = _get_json(url, DEFAULT_TIMEOUT if timeout is None else timeout)
    try:
        result = parse_object(raw)
    except ValueError as e:
        raise WebisError("bad_response", str(e), url) from e
    result["source"] = url
    return result
