"""Read-only HTTP client for the P-BEAST REST API.

Endpoints and query parameters match `atlas-tdaq-software/pbeast` (`bin/server_web.cpp`).
Every HTTP GET request is recorded via `tdaq_runtime.core.tooling.record_query("pbeast", ...)`
so CLI `-v` mode prints the exact P-BEAST query URL and parameters for debugging.
"""

from __future__ import annotations

import html
import random
import re
import ssl
import threading
import time
from urllib.parse import urlencode

import httpx

from tdaq_runtime.core import tooling

from . import config
from .errors import PBeastError

DEFAULT_URL = config.DEFAULT_PBEAST_URL

_STATUS = {
    400: "bad_request",
    401: "auth_required",
    403: "forbidden",
    404: "not_found",
    429: "unavailable",
    500: "server_error",
    502: "unavailable",
    503: "unavailable",
    504: "timeout",
}
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_VALID_METHODS = frozenset({
    "health",
    "about",
    "getPartitionNames",
    "getClassNames",
    "getAttributeNames",
    "getObjectNames",
    "readSeries",
})
_MAX_RETRIES = 2
_RETRY_BASE_SECONDS = 0.02

_POOL_LOCK = threading.Lock()
_SSL_CACHE: dict[str | None, ssl.SSLContext] = {}
_POOLED_CLIENT: httpx.Client | None = None
_POOLED_BUNDLE: str | None = None
_POOLED_INITIALIZED = False


def base_url() -> str:
    """Return the validated P-BEAST base URL without a trailing slash."""
    return config.pbeast_url()


def _verify(bundle: str | None) -> ssl.SSLContext:
    with _POOL_LOCK:
        cached = _SSL_CACHE.get(bundle)
        if cached is not None:
            return cached
    try:
        ctx = ssl.create_default_context()
        if bundle:
            ctx.load_verify_locations(cafile=bundle)
    except (OSError, ssl.SSLError) as e:
        raise PBeastError("bad_ca_bundle", f"cannot load PBEAST_CA_BUNDLE: {e}") from e
    with _POOL_LOCK:
        _SSL_CACHE[bundle] = ctx
    return ctx


def _client() -> httpx.Client:
    global _POOLED_CLIENT, _POOLED_BUNDLE, _POOLED_INITIALIZED
    bundle = config.pbeast_ca_bundle()
    with _POOL_LOCK:
        if (
            _POOLED_INITIALIZED
            and _POOLED_CLIENT is not None
            and not _POOLED_CLIENT.is_closed
            and _POOLED_BUNDLE == bundle
        ):
            return _POOLED_CLIENT
    ctx = _verify(bundle)
    with _POOL_LOCK:
        if (
            _POOLED_INITIALIZED
            and _POOLED_CLIENT is not None
            and not _POOLED_CLIENT.is_closed
            and _POOLED_BUNDLE == bundle
        ):
            return _POOLED_CLIENT
        client = httpx.Client(
            timeout=httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            verify=ctx,
            follow_redirects=False,
        )
        _POOLED_CLIENT = client
        _POOLED_BUNDLE = bundle
        _POOLED_INITIALIZED = True
        return client


def reset_client() -> None:
    """Close and clear the pooled HTTP client and SSL context cache."""
    global _POOLED_CLIENT, _POOLED_BUNDLE, _POOLED_INITIALIZED
    with _POOL_LOCK:
        old = _POOLED_CLIENT
        _POOLED_CLIENT = None
        _POOLED_BUNDLE = None
        _POOLED_INITIALIZED = False
        _SSL_CACHE.clear()
    if old is not None and not old.is_closed:
        try:
            old.close()
        except Exception:
            pass


_PRE_TAG = re.compile(r"<pre\b[^>]*>(.*?)</pre>", re.DOTALL | re.IGNORECASE)
_ANY_TAG = re.compile(r"<[^>]+>")


def _message(text: str) -> str:
    m = _PRE_TAG.search(text)
    raw = m.group(1) if m else _ANY_TAG.sub(" ", text)
    return " ".join(html.unescape(raw).split())[:300]


def _do_get(url: str, params: dict) -> httpx.Response:
    c = _client()
    if c is _POOLED_CLIENT:
        return c.get(url, params=params)
    with c:
        return c.get(url, params=params)


def format_query(url: str, params: dict) -> str:
    """Format the full P-BEAST GET URL + query string for `-v` debug printing."""
    return f"{url}?{urlencode(params)}" if params else url


def get_json(method: str, params: dict | None = None):
    """Execute a read-only GET request against a P-BEAST endpoint and decode its JSON body."""
    if method not in _VALID_METHODS:
        raise PBeastError("bad_request", f"unsupported P-BEAST method: {method!r}")
    try:
        root = base_url()
    except ValueError as e:
        raise PBeastError("bad_request", str(e)) from e

    url = f"{root}/tdaq/pbeast/{method}"
    safe_url = config.redact_url_userinfo(url)
    req_params = params or {}
    tooling.record_query("pbeast", format_query(safe_url, req_params))

    last_resp: httpx.Response | None = None
    for attempt in range(1 + _MAX_RETRIES):
        try:
            r = _do_get(url, req_params)
        except httpx.TimeoutException as e:
            if attempt < _MAX_RETRIES:
                time.sleep(_RETRY_BASE_SECONDS * (2**attempt) * (0.5 + random.random() * 0.5))
                continue
            raise PBeastError(
                "timeout",
                "P-BEAST did not answer in time; check the VPN or ask for a shorter period",
                safe_url,
            ) from e
        except httpx.RemoteProtocolError as e:
            if attempt < _MAX_RETRIES:
                time.sleep(_RETRY_BASE_SECONDS * (2**attempt))
                continue
            raise PBeastError("unreachable", f"cannot reach P-BEAST: {e}", safe_url) from e
        except httpx.HTTPError as e:
            raise PBeastError("unreachable", f"cannot reach P-BEAST: {e}", safe_url) from e

        if r.status_code in _RETRY_STATUSES and attempt < _MAX_RETRIES:
            last_resp = r
            time.sleep(_RETRY_BASE_SECONDS * (2**attempt) * (0.5 + random.random() * 0.5))
            continue
        last_resp = r
        break

    assert last_resp is not None
    r = last_resp
    if r.is_redirect:
        loc = r.headers.get("location", "")
        if any(k in loc.lower() for k in ("auth", "login", "sso", "oauth", "signin")) or not loc:
            raise PBeastError(
                "auth_required",
                "P-BEAST redirected to a login page",
                safe_url,
                http_status=r.status_code,
            )
        raise PBeastError(
            "unavailable",
            f"P-BEAST redirected unexpectedly ({r.status_code})",
            safe_url,
            http_status=r.status_code,
        )
    if r.status_code != 200:
        raise PBeastError(
            _STATUS.get(r.status_code, f"http_{r.status_code}"),
            _message(r.text),
            safe_url,
            http_status=r.status_code,
        )
    try:
        return r.json()
    except ValueError as e:
        raise PBeastError("bad_response", "P-BEAST reply is not JSON", safe_url) from e


def health() -> dict:
    r = get_json("health")
    if not isinstance(r, dict):
        raise PBeastError("bad_response", "health: expected a JSON object")
    return r


MAX_NAMES = 5000  # server default is 64 and truncates silently


def _names(method: str, **params) -> list[str]:
    r = get_json(method, {**params, "maxDataPoints": MAX_NAMES})
    if not isinstance(r, dict) or not isinstance(r.get("list"), list):
        raise PBeastError("bad_response", f"{method}: expected {{'list': [...]}}")
    if any(not isinstance(x, str) for x in r["list"]):
        raise PBeastError("bad_response", f"{method}: expected list of strings")
    return r["list"]


def partitions() -> list[str]:
    return _names("getPartitionNames")


def classes(partition: str) -> list[str]:
    return _names("getClassNames", partition=partition)


def attributes(partition: str, cls: str) -> list[str]:
    return _names("getAttributeNames", partition=partition, **{"class": cls})


def objects(partition: str, cls: str, attribute: str, start: int, end: int) -> list[str]:
    """Objects updated in `[start, end]` (seconds since epoch)."""
    return _names(
        "getObjectNames",
        partition=partition,
        attribute=attribute,
        **{"class": cls, "from": start, "to": end},
    )


_SAFE_PART = re.compile(r"^[A-Za-z0-9_:-]+$")
_SAFE_ATTR = re.compile(r"^[A-Za-z0-9_:/-]+$")


def series_id(partition: str, cls: str, attribute: str, obj: str) -> str:
    """Build `partition.class.attribute.object` with strict identifier checks."""
    for what, v, rx in (
        ("partition", partition, _SAFE_PART),
        ("class", cls, _SAFE_PART),
        ("attribute", attribute, _SAFE_ATTR),
    ):
        if not isinstance(v, str) or not v or not rx.fullmatch(v):
            raise PBeastError("bad_name", f"{what} must be a plain identifier, got {v!r}")
    if not isinstance(obj, str) or not obj:
        raise PBeastError("bad_name", "object name is required")
    if (
        ";" in obj
        or any(ch.isspace() for ch in obj)
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in obj)
    ):
        raise PBeastError(
            "bad_name",
            "object name must not contain ';', whitespace, or control characters",
        )
    return f"{partition}.{cls}.{attribute}.{obj}"


MAX_POINTS = 5000


def read_series(
    sid: str,
    start: int,
    end: int,
    prev_seconds: int = 60,
    regexp: bool = False,
) -> list:
    """Raw series for one object (`start`/`end` in epoch seconds; `readRawData=true`)."""
    r = get_json(
        "readSeries",
        {
            "id": sid,
            "plotType": "line",
            "from": start,
            "to": end,
            "prevInterval": prev_seconds,
            "nextInterval": 0,
            "isRegexp": str(regexp).lower(),
            "readRawData": "true",
            "useFQN": "false",
            "maxDataPoints": MAX_POINTS,
        },
    )
    if not isinstance(r, list):
        raise PBeastError("bad_response", "readSeries: expected a list of series")
    return r
