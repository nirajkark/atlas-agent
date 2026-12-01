"""Read-only client for the P-BEAST REST API.

Endpoints and parameters were taken from the server source (atlas-tdaq-software/pbeast,
bin/server_web.cpp). Any failure raises PBeastError; nothing is defaulted.
"""

import os

import httpx

from errors import PBeastError

DEFAULT_URL = "https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api"


def base_url() -> str:
    return os.environ.get("PBEAST_URL", DEFAULT_URL).rstrip("/")


def _client() -> httpx.Client:
    return httpx.Client(timeout=20.0)


def get_json(method: str, params: dict | None = None):
    url = f"{base_url()}/tdaq/pbeast/{method}"
    with _client() as c:
        r = c.get(url, params=params or {})
    return r.json()
