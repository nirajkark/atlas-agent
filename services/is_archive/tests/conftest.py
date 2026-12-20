"""Shared fixtures for `tdaq_is_archive` offline unit tests (never touch live P-BEAST)."""

from __future__ import annotations

import httpx
import pytest

from tdaq_is_archive import pbeast, validation


@pytest.fixture(autouse=True)
def _reset_validation_cache():
    validation.clear_cache()
    yield
    validation.clear_cache()


@pytest.fixture
def fake_pbeast(monkeypatch):
    """Install a mock HTTP handler for `pbeast._client` and record requests."""
    monkeypatch.delenv("PBEAST_URL", raising=False)
    seen: list[httpx.Request] = []

    def install(status=200, body=None, text=None, headers=None, exc=None):
        def handler(request):
            seen.append(request)
            if exc:
                raise exc
            if text is not None:
                return httpx.Response(status, text=text, headers=headers)
            return httpx.Response(status, json=body, headers=headers)

        monkeypatch.setattr(
            pbeast, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
        )

    install.seen = seen
    return install
