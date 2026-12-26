"""Unit tests for `tdaq_is_archive.config` and `tdaq_is_archive.pbeast`."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from tdaq_is_archive import config, pbeast
from tdaq_is_archive.errors import PBeastError
from tdaq_runtime.core import tooling


def test_config_pbeast_url_is_lazy_and_validated(monkeypatch):
    monkeypatch.delenv("PBEAST_URL", raising=False)
    assert config.pbeast_url() == config.DEFAULT_PBEAST_URL

    monkeypatch.setenv("PBEAST_URL", "https://pbeast.example/api/")
    assert config.pbeast_url() == "https://pbeast.example/api"

    monkeypatch.setenv("PBEAST_URL", "ftp://bad.example/api")
    with pytest.raises(ValueError, match="Unsupported URL scheme"):
        config.pbeast_url()


def test_config_pbeast_ca_bundle_resolves_bundled_cert_and_override(monkeypatch):
    monkeypatch.delenv("PBEAST_CA_BUNDLE", raising=False)
    bundle = config.pbeast_ca_bundle()
    assert bundle is not None
    assert Path(bundle).name == "cern-ca.pem"
    assert Path(bundle).is_file()

    monkeypatch.setenv("PBEAST_CA_BUNDLE", "/custom/ca.pem")
    assert config.pbeast_ca_bundle() == "/custom/ca.pem"


def test_config_root_controller():
    assert config.root_controller("initial") == "DefaultRootController"
    assert config.root_controller("ATLAS") == "RootController"


def test_get_json_records_exact_pbeast_query_and_redacts_userinfo(fake_pbeast, monkeypatch):
    fake_pbeast(
        200,
        body=[
            {
                "label": "RunCtrl.RootController",
                "isString": True,
                "tags": {
                    "partition": "ATLAS",
                    "class": "RCStateInfo",
                    "attribute": "state",
                    "object": "RunCtrl.RootController",
                },
                "datapoints": [],
            }
        ],
    )
    monkeypatch.setenv("PBEAST_URL", "https://alice:supersecret@pbeast.example/api")
    tooling._reset_queries()
    pbeast.read_series("ATLAS.RCStateInfo.state.RunCtrl.RootController", 1760940000, 1760943600)
    qs = tooling._pop_queries()
    assert len(qs) == 1
    assert qs[0]["service"] == "pbeast"
    assert "supersecret" not in qs[0]["url"]
    assert "alice@" not in qs[0]["url"]
    assert "readSeries?" in qs[0]["url"]
    assert "readRawData=true" in qs[0]["url"]
    assert "isRegexp=false" in qs[0]["url"]
    assert "from=1760940000" in qs[0]["url"]


def test_get_json_retries_transient_503_and_maps_login_redirect(monkeypatch):
    attempts = {"n": 0}

    def retry_handler(request):
        attempts["n"] += 1
        if attempts["n"] < 2:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json={"healthy": True})

    monkeypatch.delenv("PBEAST_URL", raising=False)
    monkeypatch.setattr(
        pbeast, "_client", lambda: httpx.Client(transport=httpx.MockTransport(retry_handler))
    )
    assert pbeast.health() == {"healthy": True}
    assert attempts["n"] == 2

    def redirect_handler(request):
        return httpx.Response(302, headers={"location": "https://auth.cern.ch/login"})

    monkeypatch.setattr(
        pbeast, "_client", lambda: httpx.Client(transport=httpx.MockTransport(redirect_handler))
    )
    with pytest.raises(PBeastError) as exc:
        pbeast.health()
    assert exc.value.code == "auth_required"
    assert exc.value.http_status == 302
    assert exc.value.as_dict()["http_status"] == 302


def test_series_id_rejects_semicolon_whitespace_and_control_chars():
    assert pbeast.series_id("ATLAS", "RCStateInfo", "state", "RunCtrl.RootController") == (
        "ATLAS.RCStateInfo.state.RunCtrl.RootController"
    )
    for bad_obj in (
        "a;b",
        "RunCtrl.Root Controller",
        "a\tb",
        "a\nb",
        "a\r\nb",
        " leading",
        "a\x00b",
        "a\x1fb",
        "a\x7fb",
    ):
        with pytest.raises(PBeastError) as exc:
            pbeast.series_id("ATLAS", "RCStateInfo", "state", bad_obj)
        assert exc.value.code == "bad_name"


def test_client_pool_is_thread_safe_and_never_closes_in_use_client(monkeypatch):
    pbeast.reset_client()
    barrier = threading.Barrier(4)
    real_verify = pbeast._verify

    def synchronized_verify(bundle):
        ctx = real_verify(bundle)
        barrier.wait(timeout=5)
        return ctx

    monkeypatch.setattr(pbeast, "_verify", synchronized_verify)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            clients = list(pool.map(lambda _: pbeast._client(), range(4)))
        assert len({id(c) for c in clients}) == 1
        assert all(not c.is_closed for c in clients)
    finally:
        pbeast.reset_client()
