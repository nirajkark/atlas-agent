"""Fake P-BEAST server: tests never touch the network."""

import httpx
import pytest

import pbeast


@pytest.fixture
def server(monkeypatch):
    """server(status, body) installs a reply; server.seen collects the requests.

    Clears PBEAST_REPLAY and PBEAST_URL so developer shell env vars cannot leak into tests.
    """
    monkeypatch.delenv("PBEAST_REPLAY", raising=False)
    monkeypatch.delenv("PBEAST_URL", raising=False)
    seen = []

    def install(status=200, body=None, text=None, headers=None, exc=None):
        def handler(request):
            seen.append(request)
            if exc:
                raise exc
            if text is not None:
                return httpx.Response(status, text=text, headers=headers)
            return httpx.Response(status, json=body, headers=headers)
        monkeypatch.setattr(pbeast, "_client",
                            lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    install.seen = seen
    return install
