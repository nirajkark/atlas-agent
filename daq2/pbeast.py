"""Read-only client for the P-BEAST REST API.

Endpoints and parameters were taken from the server source (atlas-tdaq-software/pbeast,
bin/server_web.cpp). Any failure raises PBeastError; nothing is defaulted.
"""

import html
import os
import pathlib
import random
import re
import ssl
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

from errors import PBeastError

DEFAULT_URL = "https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api"
CERN_CA = str(pathlib.Path(__file__).with_name("certs") / "cern-ca.pem")

_STATUS = {
    400: "bad_request", 401: "auth_required", 403: "forbidden", 404: "not_found",
    429: "unavailable", 500: "server_error", 502: "unavailable", 503: "unavailable",
    504: "timeout",
}
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_VALID_METHODS = frozenset({
    "health", "about", "getPartitionNames", "getClassNames",
    "getAttributeNames", "getObjectNames", "readSeries",
})
_MAX_RETRIES = 2
_RETRY_BASE_SECONDS = 0.02

_POOL_LOCK = threading.Lock()
_SSL_CACHE: dict[str, ssl.SSLContext] = {}
_POOLED_CLIENT: httpx.Client | None = None
_POOLED_BUNDLE: str | None = None


def base_url() -> str:
    return os.environ.get("PBEAST_URL", DEFAULT_URL).rstrip("/")


def _redact_url(url: str) -> str:
    """Strip any userinfo (user:pass@) before recording a URL in errors/logs."""
    try:
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None:
            host = parts.hostname or ""
            if parts.port:
                host = f"{host}:{parts.port}"
            return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))
    except ValueError:
        pass
    return url


def _verify() -> ssl.SSLContext:
    """System CAs plus the CERN chain (CERN Root CA 2 + CERN CA, from cafiles.cern.ch).

    Cached per bundle path. Checking is never disabled; PBEAST_CA_BUNDLE replaces the bundled file.
    """
    bundle = os.environ.get("PBEAST_CA_BUNDLE") or CERN_CA
    with _POOL_LOCK:
        cached = _SSL_CACHE.get(bundle)
        if cached is not None:
            return cached
    try:
        ctx = ssl.create_default_context()
        ctx.load_verify_locations(cafile=bundle)
    except (OSError, ssl.SSLError) as e:
        raise PBeastError("bad_ca_bundle", f"cannot load PBEAST_CA_BUNDLE: {e}") from e
    with _POOL_LOCK:
        _SSL_CACHE[bundle] = ctx
    return ctx


def _client() -> httpx.Client:
    """Return a shared thread-safe pooled httpx.Client (rebuilt only if CA bundle changes)."""
    global _POOLED_CLIENT, _POOLED_BUNDLE
    bundle = os.environ.get("PBEAST_CA_BUNDLE") or CERN_CA
    with _POOL_LOCK:
        if _POOLED_CLIENT is not None and not _POOLED_CLIENT.is_closed and _POOLED_BUNDLE == bundle:
            return _POOLED_CLIENT
    ctx = _verify()
    client = httpx.Client(
        timeout=httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0),
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        verify=ctx,
        follow_redirects=False,
    )
    with _POOL_LOCK:
        old = _POOLED_CLIENT
        _POOLED_CLIENT = client
        _POOLED_BUNDLE = bundle
    if old is not None and not old.is_closed:
        try:
            old.close()
        except Exception:
            pass
    return client


def reset_client() -> None:
    """Close and clear pooled HTTP client and SSL context cache (for tests or config reload)."""
    global _POOLED_CLIENT, _POOLED_BUNDLE
    with _POOL_LOCK:
        old = _POOLED_CLIENT
        _POOLED_CLIENT = None
        _POOLED_BUNDLE = None
        _SSL_CACHE.clear()
    if old is not None and not old.is_closed:
        try:
            old.close()
        except Exception:
            pass


_PRE_TAG = re.compile(r"<pre\b[^>]*>(.*?)</pre>", re.S | re.I)
_ANY_TAG = re.compile(r"<[^>]+>")


def _message(text: str) -> str:
    """P-BEAST errors are HTML: <html>...<pre>\nmessage</pre>... (report_http_error)."""
    m = _PRE_TAG.search(text)
    raw = m.group(1) if m else _ANY_TAG.sub(" ", text)
    return " ".join(html.unescape(raw).split())[:300]


def _do_get(url: str, params: dict) -> httpx.Response:
    c = _client()
    if c is _POOLED_CLIENT:
        return c.get(url, params=params)
    with c:
        return c.get(url, params=params)


def get_json(method: str, params: dict | None = None):
    if method not in _VALID_METHODS:
        raise PBeastError("bad_request", f"unsupported P-BEAST method: {method!r}")
    if replay_dir := os.environ.get("PBEAST_REPLAY"):        # recorded fixtures instead of server
        import replay
        return replay.get_json(replay_dir, method, params or {})
    url = f"{base_url()}/tdaq/pbeast/{method}"
    safe_url = _redact_url(url)
    req_params = params or {}

    last_resp = None
    for attempt in range(1 + _MAX_RETRIES):
        try:
            r = _do_get(url, req_params)
        except httpx.TimeoutException as e:
            if attempt < _MAX_RETRIES:
                time.sleep(_RETRY_BASE_SECONDS * (2 ** attempt) * (0.5 + random.random() * 0.5))
                continue
            raise PBeastError("timeout", "P-BEAST did not answer in time; check the VPN or ask for "
                              "a shorter period", safe_url) from e
        except httpx.RemoteProtocolError as e:
            if attempt < _MAX_RETRIES:
                time.sleep(_RETRY_BASE_SECONDS * (2 ** attempt))
                continue
            raise PBeastError("unreachable", f"cannot reach P-BEAST: {e}", safe_url) from e
        except httpx.HTTPError as e:
            raise PBeastError("unreachable", f"cannot reach P-BEAST: {e}", safe_url) from e

        if r.status_code in _RETRY_STATUSES and attempt < _MAX_RETRIES:
            last_resp = r
            time.sleep(_RETRY_BASE_SECONDS * (2 ** attempt) * (0.5 + random.random() * 0.5))
            continue
        last_resp = r
        break

    r = last_resp
    if r.is_redirect:
        loc = r.headers.get("location", "")
        if any(k in loc.lower() for k in ("auth", "login", "sso", "oauth", "signin")) or not loc:
            raise PBeastError("auth_required", "P-BEAST redirected to a login page", safe_url)
        raise PBeastError("unavailable", f"P-BEAST redirected unexpectedly ({r.status_code})", safe_url)
    if r.status_code != 200:
        raise PBeastError(_STATUS.get(r.status_code, f"http_{r.status_code}"),
                          _message(r.text), safe_url)
    try:
        return r.json()
    except ValueError as e:
        raise PBeastError("bad_response", "P-BEAST reply is not JSON", safe_url) from e


def health() -> dict:
    r = get_json("health")
    if not isinstance(r, dict):
        raise PBeastError("bad_response", "health: expected a JSON object")
    return r


MAX_NAMES = 5000   # the server default is 64 and it truncates silently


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
    """Objects updated in the window (seconds since the epoch)."""
    return _names("getObjectNames", partition=partition, attribute=attribute,
                  **{"class": cls, "from": start, "to": end})


_SAFE_PART = re.compile(r"^[A-Za-z0-9_:-]+$")
_SAFE_ATTR = re.compile(r"^[A-Za-z0-9_:/-]+$")


def series_id(partition: str, cls: str, attribute: str, obj: str) -> str:
    """partition.class.attribute.object - the IS CLASS, not the IS server as in Webis.

    The server splits on the first three dots, so only the object may contain dots; a
    ';' would start a second query. partition/class/attribute must be plain identifiers
    without dots, regex metacharacters, whitespace, or control characters (nested IS
    struct attributes may contain '/').
    """
    for what, v, rx in (
        ("partition", partition, _SAFE_PART),
        ("class", cls, _SAFE_PART),
        ("attribute", attribute, _SAFE_ATTR),
    ):
        if not isinstance(v, str) or not v or not rx.fullmatch(v):
            raise PBeastError("bad_name", f"{what} must be a plain identifier, got {v!r}")
    if not isinstance(obj, str) or not obj:
        raise PBeastError("bad_name", "object name is required")
    if any(ch in obj for ch in (";", "\x00", "\r", "\n")):
        raise PBeastError("bad_name", "object name must not contain ';' or control characters")
    return f"{partition}.{cls}.{attribute}.{obj}"


def regex_series_id(partition: str, cls: str, attribute: str, obj_regex: str) -> str:
    """Build a safe regex series id where partition/class/attribute are strictly validated."""
    return series_id(partition, cls, attribute, obj_regex)


MAX_POINTS = 5000


def read_series(sid: str, start: int, end: int, prev_seconds: int = 60,
                regexp: bool = False) -> list:
    """Raw series for one object. `start`/`end` in seconds since the epoch.

    isRegexp is off unless a fixed pattern of ours is used (the server default is ON and could match other objects); raw data is
    requested so state changes are not averaged away; nextInterval is 0 so that nothing
    after the window is returned.
    """
    r = get_json("readSeries", {
        "id": sid, "plotType": "line", "from": start, "to": end,
        "prevInterval": prev_seconds, "nextInterval": 0, "isRegexp": str(regexp).lower(),
        "readRawData": "true", "useFQN": "false", "maxDataPoints": MAX_POINTS})
    if not isinstance(r, list):
        raise PBeastError("bad_response", "readSeries: expected a list of series")
    return r


def _normalize_update_ms(t) -> int:
    if isinstance(t, bool) or not isinstance(t, (int, float)):
        raise ValueError(f"non-numeric update timestamp: {t!r}")
    iv = int(t)
    # In one code path server_web.cpp forgets to convert microseconds (or nanoseconds).
    if iv > 10 ** 17:
        return iv // 1_000_000
    if iv > 10 ** 14:
        return iv // 1_000
    return iv


def read_updates_checked(sid: str, start: int, end: int) -> tuple[list[int], bool]:
    """(milliseconds published inside [start, end], possibly_truncated)."""
    limit = 4 * MAX_POINTS
    r = get_json("readSeries", {
        "id": sid, "plotType": "line", "from": start, "to": end, "prevInterval": 0,
        "nextInterval": 0, "isRegexp": "false", "readRawData": "true", "useFQN": "false",
        "showAllUpdates": "true", "maxDataPoints": limit})
    if not isinstance(r, list):
        raise PBeastError("bad_response", "readSeries: expected a list of series")
    if len(r) > 1:
        raise PBeastError("ambiguous_series", f"expected one series, got {len(r)}")
    try:
        raw_pts = r[0]["datapoints"] if r else []
        truncated = len(raw_pts) >= limit
        ms = {_normalize_update_ms(t) for t, v in raw_pts if v is not None}
    except (KeyError, TypeError, ValueError) as e:
        raise PBeastError("bad_response", f"unexpected update points: {e}") from e
    return sorted(t for t in ms if start * 1000 <= t <= end * 1000), truncated


def read_updates(sid: str, start: int, end: int) -> list[int]:
    """Milliseconds at which the object was published inside the window."""
    ms, _ = read_updates_checked(sid, start, end)
    return ms
