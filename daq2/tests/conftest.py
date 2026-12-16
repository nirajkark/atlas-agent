"""Shared fixtures for DAQ-2 offline unit tests (never touch live P-BEAST)."""

import pathlib
import sys

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pbeast
import validation


@pytest.fixture(autouse=True)
def _reset_validation_cache():
    validation.clear_cache()
    yield
    validation.clear_cache()


@pytest.fixture
def fake_pbeast(monkeypatch):
    """Install a mock HTTP handler for `pbeast._client` and record requests."""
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
        monkeypatch.setattr(
            pbeast, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
        )

    install.seen = seen
    return install
