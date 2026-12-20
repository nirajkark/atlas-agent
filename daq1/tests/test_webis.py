import httpx
import pytest

import webis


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


def test_get_json_handles_http_error_and_records_query(monkeypatch):
    class FakeResp:
        status_code = 200
        def json(self):
            return ["initial", "ATLAS"]

    monkeypatch.setattr(httpx, "get", lambda url, params=None, timeout=None: FakeResp())
    assert webis.list_partitions() == ["initial", "ATLAS"]

    class ErrResp:
        status_code = 404
        text = "not found"
        def json(self):
            return {"error": "invalid_partition", "error_description": "No such partition"}

    monkeypatch.setattr(httpx, "get", lambda url, params=None, timeout=None: ErrResp())
    with pytest.raises(webis.WebisError) as exc:
        webis.list_servers("NOPE")
    assert exc.value.code == "invalid_partition"


def test_webis_url_is_lazy_and_object_url_reports_real_invalid_object(monkeypatch):
    monkeypatch.setenv("WEBIS_URL", "http://webis-env.cern.ch:9090/")
    assert webis.webis_url() == "http://webis-env.cern.ch:9090"
    assert webis.object_url("ATLAS", "RunCtrl", "RootController").startswith(
        "http://webis-env.cern.ch:9090/info/current/ATLAS/"
    )

    # Monkeypatching webis.WEBIS_URL continues to work cleanly too
    monkeypatch.setattr(webis, "WEBIS_URL", "http://webis-patched.cern.ch:8081/")
    assert webis.webis_url() == "http://webis-patched.cern.ch:8081"

    for bad_obj in ("bad/obj", "..", "a?x=1"):
        with pytest.raises(webis.WebisError) as exc:
            webis.object_url("ATLAS", "RunCtrl", bad_obj)
        assert exc.value.code == "invalid_name"
        assert repr(bad_obj) in exc.value.description
