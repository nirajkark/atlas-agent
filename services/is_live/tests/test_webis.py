"""Tests for `tdaq_is_live.config` and `tdaq_is_live.webis`."""

from __future__ import annotations

import httpx
import pytest
from tdaq_is_live import config, webis

from tdaq_runtime.core import tooling


def test_config_is_lazy_and_validates_urls_and_timeouts(monkeypatch):
    monkeypatch.delenv("WEBIS_URL", raising=False)
    monkeypatch.delenv("WEBIS_TZ", raising=False)
    monkeypatch.delenv("WEBIS_TIMEOUT", raising=False)
    assert config.webis_url() == "http://127.0.0.1:8080"
    assert config.webis_tz() == "Europe/Zurich"
    assert config.webis_timeout() == 15.0
    assert config.list_objects_timeout() == 20.0
    assert config.root_controller("initial") == "DefaultRootController"
    assert config.root_controller("ATLAS") == "RootController"

    monkeypatch.setenv("WEBIS_URL", "https://webis.cern.ch:8443/")
    monkeypatch.setenv("WEBIS_TZ", "UTC")
    monkeypatch.setenv("WEBIS_TIMEOUT", "25.5")
    assert config.webis_url() == "https://webis.cern.ch:8443"
    assert config.webis_tz() == "UTC"
    assert config.webis_timeout() == 25.5
    assert config.list_objects_timeout() == 25.5

    monkeypatch.setenv("WEBIS_URL", "ftp://user:secret@webis.cern.ch/info")
    with pytest.raises(ValueError, match="Unsupported URL scheme") as exc:
        config.webis_url()
    assert "secret" not in str(exc.value)


def test_parse_object_reads_attributes_and_descriptions():
    raw = [
        "RunCtrl.RootController",
        "RCStateInfo",
        "20/11/26 10:00:00.123456",
        {"name": "state", "descr": "FSM state", "type": "string", "value": "RUNNING"},
        {"name": "fault", "descr": "Fault flag", "type": "bool", "value": False},
    ]
    obj = webis.parse_object(raw)
    assert obj["name"] == "RunCtrl.RootController"
    assert obj["type"] == "RCStateInfo"
    assert obj["attributes"] == {"state": "RUNNING", "fault": False}
    assert obj["descriptions"]["state"] == "FSM state"


def test_object_url_rejects_traversal_and_separators():
    for bad in ("", "..", "a/b", "a?x=1", "a#frag"):
        with pytest.raises(webis.WebisError) as exc:
            webis.object_url(bad, "RunCtrl", "RootController")
        assert exc.value.code == "invalid_name"


def test_webis_url_is_lazy_and_object_url_reports_real_invalid_object(monkeypatch):
    monkeypatch.setenv("WEBIS_URL", "http://webis-env.cern.ch:9090/")
    assert webis.webis_url() == "http://webis-env.cern.ch:9090"
    assert webis.object_url("ATLAS", "RunCtrl", "RootController").startswith(
        "http://webis-env.cern.ch:9090/info/current/ATLAS/"
    )

    for bad_obj in ("bad/obj", "..", "a?x=1"):
        with pytest.raises(webis.WebisError) as exc:
            webis.object_url("ATLAS", "RunCtrl", bad_obj)
        assert exc.value.code == "invalid_name"
        assert repr(bad_obj) in exc.value.description


def test_shared_client_disables_redirects():
    client = webis._shared_client()
    assert client.follow_redirects is False


def test_get_json_handles_http_error_and_records_query(monkeypatch):
    class FakeResp:
        status_code = 200

        def json(self):
            return ["initial", "ATLAS"]

    monkeypatch.setattr(httpx, "get", lambda url, params=None, timeout=None: FakeResp())
    tooling._reset_queries()
    try:
        assert webis.list_partitions() == ["initial", "ATLAS"]
        queries = tooling._pop_queries()
    finally:
        tooling.bind_query_buffer(None)
    assert len(queries) == 1
    assert queries[0]["service"] == "webis"
    assert queries[0]["url"].endswith("/info/current?format=json")

    class ErrResp:
        status_code = 404
        text = "not found"

        def json(self):
            return {"error": "invalid_partition", "error_description": "No such partition"}

    monkeypatch.setattr(httpx, "get", lambda url, params=None, timeout=None: ErrResp())
    with pytest.raises(webis.WebisError) as exc:
        webis.list_servers("NOPE")
    assert exc.value.code == "invalid_partition"


def test_userinfo_is_redacted_in_errors_sources_and_recorded_queries(monkeypatch):
    monkeypatch.setenv("WEBIS_URL", "https://alice:s3cr3t@webis.cern.ch:8443")

    def boom(url, params=None, timeout=None):
        raise httpx.ConnectError(f"failed connecting to {url}")

    monkeypatch.setattr(httpx, "get", boom)
    tooling._reset_queries()
    try:
        with pytest.raises(webis.WebisError) as exc:
            webis.list_partitions()
        queries = tooling._pop_queries()
    finally:
        tooling.bind_query_buffer(None)

    assert "s3cr3t" not in exc.value.url
    assert "s3cr3t" not in exc.value.description
    assert "s3cr3t" not in str(exc.value)
    assert exc.value.url == "https://webis.cern.ch:8443/info/current"
    assert queries == [{"service": "webis", "url": "https://webis.cern.ch:8443/info/current?format=json"}]

    class OkObj:
        status_code = 200

        def json(self):
            return [
                "RunCtrl.RootController",
                "RCStateInfo",
                "20/11/26 10:00:00",
                {"name": "state", "descr": "", "type": "string", "value": "RUNNING"},
            ]

    monkeypatch.setattr(httpx, "get", lambda url, params=None, timeout=None: OkObj())
    obj = webis.get_object("ATLAS", "RunCtrl", "RootController")
    assert "s3cr3t" not in obj["source"]
    assert obj["source"] == "https://webis.cern.ch:8443/info/current/ATLAS/is/RunCtrl/RunCtrl.RootController"
