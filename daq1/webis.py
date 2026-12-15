"""Minimal read-only client for Webis (IS over HTTP).

URL scheme (same as ATLAS.js loadInfo):
    /info/current/<partition>/is/<server>/<server>.<object>?format=json

Webis returns an IS object as a JSON array:
    [ "<server>.<object>", "<IS type>", "<DD/MM/YY HH:MM:SS.us>", {attr}, {attr}, ... ]
where each attr is {"name", "descr", "type", "range", "value"}.

Rule: never invent values. Any failure raises WebisError; nothing is defaulted.
WEBIS_REPLAY=<cassette.json> answers from a recording instead (cassette.py).
"""

import os
import threading
from urllib.parse import quote

import httpx
from vcr.errors import CannotOverwriteExistingCassetteException

import cassette

WEBIS_URL = os.environ.get("WEBIS_URL", "http://127.0.0.1:8080")
DEFAULT_TIMEOUT = float(os.environ.get("WEBIS_TIMEOUT", "15.0"))
LIST_OBJECTS_TIMEOUT = max(20.0, DEFAULT_TIMEOUT)
# WEBIS_REPLAY=<cassette.json>: answer every request from a recording (cassette.py).
if os.environ.get("WEBIS_REPLAY"):
    cassette.start(os.environ["WEBIS_REPLAY"])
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
    """Validate and URL-encode a single Webis path segment (no traversal or slashes)."""
    if not isinstance(value, str) or not value or value in (".", ".."):
        raise WebisError("invalid_name", f"invalid {what}: {value!r}", WEBIS_URL)
    if any(ch in value for ch in ("/", "\\", "\x00", "\r", "\n", "?", "#")):
        raise WebisError("invalid_name", f"{what} must not contain path separators or control chars: {value!r}", WEBIS_URL)
    return quote(value, safe=":.-_")


def object_url(partition: str, server: str, obj: str) -> str:
    p, s = _seg(partition, "partition"), _seg(server, "server")
    o = _seg(f"{server}.{obj}", "object") if obj and isinstance(obj, str) and not any(
        ch in obj for ch in ("/", "\\", "\x00", "\r", "\n", "?", "#")
    ) and obj not in (".", "..") else _seg("", "object")
    return f"{WEBIS_URL.rstrip('/')}/info/current/{p}/is/{s}/{o}"


def parse_object(raw: list) -> dict:
    """Turn Webis's array format into a dict. Attributes are read by NAME."""
    if not isinstance(raw, list) or len(raw) < 3:
        raise ValueError(f"unexpected Webis object format: {str(raw)[:200]}")
    try:
        name, is_type, updated, *attrs = raw
        return {
            "name": name,
            "type": is_type,
            "updated": updated,  # as reported by IS: Webis server local time (per Webis API)
            "attributes": {a["name"]: a["value"] for a in attrs if isinstance(a, dict)},
            "descriptions": {a["name"]: a.get("descr", "") for a in attrs if isinstance(a, dict)},
        }
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"malformed Webis attribute entry: {e}") from e


def _get_json(url: str, timeout: float):
    """GET a Webis URL as JSON. Raises WebisError on any failure."""
    if cassette.problem():                       # replay asked for, but no recording
        raise WebisError("not_recorded", cassette.problem(), url)
    try:
        if httpx.get is _ORIG_HTTPX_GET:
            r = _shared_client().get(url, params={"format": "json"}, timeout=timeout)
        else:
            r = httpx.get(url, params={"format": "json"}, timeout=timeout)
    except httpx.HTTPError as e:
        raise WebisError("unreachable", f"cannot reach Webis: {e}", url) from e
    except CannotOverwriteExistingCassetteException as e:
        raise WebisError("not_recorded", "this request is not in the recording being "
                         "replayed", url) from e

    if r.status_code != 200:
        # Webis sends {"error": ..., "error_description": ...} on failure
        # (seen: 404 invalid_object / invalid_partition / invalid_server)
        try:
            body = r.json()
            if isinstance(body, dict):
                raise WebisError(str(body.get("error", f"http_{r.status_code}")),
                                 str(body.get("error_description", r.text[:200])), url)
            raise WebisError(f"http_{r.status_code}", r.text[:200], url)
        except ValueError:  # body was not JSON
            raise WebisError(f"http_{r.status_code}", r.text[:200], url)
    try:
        return r.json()
    except ValueError as e:
        raise WebisError("bad_response", f"not JSON: {e}", url) from e


def _url(path: str) -> str:
    return WEBIS_URL.rstrip("/") + quote(path, safe="/:.-_")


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


def list_partitions(timeout: float | None = None) -> list[str]:
    """Names of all partitions known to IPC, e.g. ["initial", "mytest"]."""
    url = f"{WEBIS_URL.rstrip('/')}/info/current"
    return _list_of(_get_json(url, DEFAULT_TIMEOUT if timeout is None else timeout), str, url)


def list_servers(partition: str, timeout: float | None = None) -> list[dict]:
    """IS servers of a partition: [{name, owner, host, pid, time, ctime}, ...]."""
    p = _seg(partition, "partition")
    url = f"{WEBIS_URL.rstrip('/')}/info/current/{p}/is"
    return _list_of(_get_json(url, DEFAULT_TIMEOUT if timeout is None else timeout), dict, url)


def list_objects(partition: str, server: str, timeout: float | None = None) -> list[dict]:
    """Objects in one IS server: [{name, type, time}, ...]."""
    p, s = _seg(partition, "partition"), _seg(server, "server")
    url = f"{WEBIS_URL.rstrip('/')}/info/current/{p}/is/{s}"
    return _list_of(_get_json(url, LIST_OBJECTS_TIMEOUT if timeout is None else timeout), dict, url)


def _list_of(raw, kind: type, url: str) -> list:
    """A Webis listing must be a JSON array of `kind`; anything else is a bad response
    (raised as WebisError so the tools report it instead of crashing)."""
    if not isinstance(raw, list) or not all(isinstance(x, kind) for x in raw):
        raise WebisError("bad_response", f"expected a list of {kind.__name__}: {str(raw)[:200]}",
                         url)
    return raw
