"""Read-only client for the P-BEAST REST API.

Endpoints and parameters were taken from the server source (atlas-tdaq-software/pbeast,
bin/server_web.cpp). Any failure raises PBeastError; nothing is defaulted.
"""

import html
import os
import pathlib
import re
import ssl

import httpx

from errors import PBeastError

DEFAULT_URL = "https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api"
CERN_CA = str(pathlib.Path(__file__).with_name("certs") / "cern-ca.pem")

_STATUS = {400: "bad_request", 401: "auth_required", 403: "forbidden", 404: "not_found",
           500: "server_error", 503: "unavailable"}


def base_url() -> str:
    return os.environ.get("PBEAST_URL", DEFAULT_URL).rstrip("/")


def _verify():
    """System CAs plus the CERN chain (CERN Root CA 2 + CERN CA, from cafiles.cern.ch).

    Checking is never disabled; PBEAST_CA_BUNDLE replaces the bundled file.
    """
    bundle = os.environ.get("PBEAST_CA_BUNDLE") or CERN_CA
    try:
        ctx = ssl.create_default_context()
        ctx.load_verify_locations(cafile=bundle)
        return ctx
    except (OSError, ssl.SSLError) as e:
        raise PBeastError("bad_ca_bundle", f"cannot load PBEAST_CA_BUNDLE: {e}") from e


def _client() -> httpx.Client:
    return httpx.Client(timeout=20.0, verify=_verify())


def _message(text: str) -> str:
    """P-BEAST errors are HTML: <html>...<pre>\nmessage</pre>... (report_http_error)."""
    m = re.search(r"<pre>(.*?)</pre>", text, re.S)
    return html.unescape(m.group(1) if m else text).strip()[:300]


def get_json(method: str, params: dict | None = None):
    if os.environ.get("PBEAST_REPLAY"):        # recorded fixtures instead of the server
        import replay
        return replay.get_json(os.environ["PBEAST_REPLAY"], method, params or {})
    url = f"{base_url()}/tdaq/pbeast/{method}"
    try:
        with _client() as c:
            r = c.get(url, params=params or {})
    except httpx.TimeoutException as e:
        raise PBeastError("timeout", "P-BEAST did not answer in time; check the VPN or ask for "
                          "a shorter period", url) from e
    except httpx.HTTPError as e:
        raise PBeastError("unreachable", f"cannot reach P-BEAST: {e}", url) from e
    if r.is_redirect:
        raise PBeastError("auth_required", "P-BEAST redirected to a login page", url)
    if r.status_code != 200:
        raise PBeastError(_STATUS.get(r.status_code, f"http_{r.status_code}"), _message(r.text), url)
    try:
        return r.json()
    except ValueError as e:
        raise PBeastError("bad_response", "P-BEAST reply is not JSON", url) from e


def health() -> dict:
    return get_json("health")


MAX_NAMES = 5000   # the server default is 64 and it truncates silently


def _names(method: str, **params) -> list[str]:
    r = get_json(method, {**params, "maxDataPoints": MAX_NAMES})
    if not isinstance(r, dict) or not isinstance(r.get("list"), list):
        raise PBeastError("bad_response", f"{method}: expected {{'list': [...]}}")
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
    sid = series_id(partition, cls, attribute, obj_regex)
    return sid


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
