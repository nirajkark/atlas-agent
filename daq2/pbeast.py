"""Read-only client for the P-BEAST REST API.

Endpoints and parameters were taken from the server source (atlas-tdaq-software/pbeast,
bin/server_web.cpp). Any failure raises PBeastError; nothing is defaulted.
"""

import html
import os
import re

import httpx

from errors import PBeastError

DEFAULT_URL = "https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api"

_STATUS = {400: "bad_request", 401: "auth_required", 403: "forbidden", 404: "not_found",
           500: "server_error", 503: "unavailable"}


def base_url() -> str:
    return os.environ.get("PBEAST_URL", DEFAULT_URL).rstrip("/")


def _client() -> httpx.Client:
    return httpx.Client(timeout=20.0)


def _message(text: str) -> str:
    """P-BEAST errors are HTML: <html>...<pre>\nmessage</pre>... (report_http_error)."""
    m = re.search(r"<pre>(.*?)</pre>", text, re.S)
    return html.unescape(m.group(1) if m else text).strip()[:300]


def get_json(method: str, params: dict | None = None):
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
