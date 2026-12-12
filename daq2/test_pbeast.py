import ssl

import httpx
import pytest

import pbeast
from errors import PBeastError


def code(fn, *a, **k):
    with pytest.raises(PBeastError) as e:
        fn(*a, **k)
    return e.value.code


def test_url_has_the_extra_tdaq_pbeast_path(server):
    server(body={})
    pbeast.get_json("health")
    assert server.seen[0].url.path == "/tbed/pbeast/api/tdaq/pbeast/health"


def test_base_url_from_environment(server, monkeypatch):
    monkeypatch.setenv("PBEAST_URL", "http://localhost:9999/")
    server(body={})
    pbeast.get_json("about")
    assert str(server.seen[0].url) == "http://localhost:9999/tdaq/pbeast/about"


def test_unreachable(server):
    server(exc=httpx.ConnectError("refused"))
    assert code(pbeast.get_json, "health") == "unreachable"


def test_timeout(server):
    server(exc=httpx.ConnectTimeout("slow"))
    assert code(pbeast.get_json, "health") == "timeout"


@pytest.mark.parametrize("status,expected", [(400, "bad_request"), (404, "not_found"),
                                             (500, "server_error"), (503, "unavailable"),
                                             (418, "http_418")])
def test_status_codes(server, status, expected):
    server(status=status, text="x")
    assert code(pbeast.get_json, "readSeries") == expected


HTML_ERROR = ("<html><title>P-BEAST BadRequest</title>\n<body> Bad User Request: <p><pre>\n"
              "missing &quot;class&quot; parameter</pre></p></body></html>")


def test_html_error_message(server):
    server(status=400, text=HTML_ERROR)
    with pytest.raises(PBeastError, match='missing "class" parameter'):
        pbeast.get_json("readSeries")


def test_login_redirect(server):
    server(status=302, text="", headers={"location": "https://auth.cern.ch/x"})
    assert code(pbeast.get_json, "health") == "auth_required"


def test_non_json_reply(server):
    server(text="<html>hello</html>")
    assert code(pbeast.get_json, "health") == "bad_response"


def test_certificates_are_checked_by_default(monkeypatch):
    monkeypatch.delenv("PBEAST_CA_BUNDLE", raising=False)
    ctx = pbeast._verify()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    names = {dict(x[0] for x in c["subject"]).get("commonName") for c in ctx.get_ca_certs()}
    assert "CERN Root Certification Authority 2" in names


def test_missing_ca_bundle_is_an_error_not_a_downgrade(monkeypatch):
    monkeypatch.setenv("PBEAST_CA_BUNDLE", "/no/such/file.pem")
    assert code(pbeast._verify) == "bad_ca_bundle"


def test_health(server):
    server(body={"healthy": True, "servers": [{"name": "s1"}]})
    assert pbeast.health()["healthy"] is True


def test_names_ask_for_more_than_the_default(server):
    server(body={"list": ["ATLAS", "initial"]})
    assert pbeast.partitions() == ["ATLAS", "initial"]
    assert server.seen[0].url.params["maxDataPoints"] == "5000"


def test_object_names_are_limited_to_the_window(server):
    server(body={"list": []})
    pbeast.objects("ATLAS", "RCStateInfo", "state", 10, 20)
    p = server.seen[0].url.params
    assert (p["class"], p["attribute"], p["from"], p["to"]) == ("RCStateInfo", "state", "10", "20")


def test_unexpected_name_reply(server):
    server(body=["x"])
    assert code(pbeast.partitions) == "bad_response"


def test_series_id_keeps_dots_in_the_object():
    assert pbeast.series_id("ATLAS", "RCStateInfo", "state", "RunCtrl.RootController") == \
        "ATLAS.RCStateInfo.state.RunCtrl.RootController"


@pytest.mark.parametrize("bad", [
    ("A.B", "c", "a", "o"), ("A", "", "a", "o"),
    ("A", "c", "a", ""), ("A", "c", "a", "o;B.c.a.o"),
    ("ATLAS|initial", "c", "a", "o"), (".*", "c", "a", "o"),
    ("ATLAS", "RC.*", "a", "o"), ("ATLAS", "c", "a+b", "o"),
    (123, "c", "a", "o"), ("ATLAS", "c", "a", "o\nbad"),
])
def test_bad_series_names(bad):
    assert code(pbeast.series_id, *bad) == "bad_name"


def test_read_series_parameters(server):
    server(body=[])
    assert pbeast.read_series("ATLAS.C.a.o", 100, 200) == []
    p = server.seen[0].url.params
    assert p["from"] == "100" and p["to"] == "200"
    assert p["isRegexp"] == "false" and p["readRawData"] == "true"
    assert p["nextInterval"] == "0"
    assert p["plotType"] == "line"      # required by the server


def test_read_series_unexpected_reply(server):
    server(body={"x": 1})
    assert code(pbeast.read_series, "ATLAS.C.a.o", 1, 2) == "bad_response"


def test_pattern_must_be_requested_explicitly(server):
    server(body=[])
    pbeast.read_series("A.C.a.x.*", 1, 2, regexp=True)
    assert server.seen[0].url.params["isRegexp"] == "true"


def test_updates_are_inside_the_window_and_in_milliseconds(server):
    server(body=[{"datapoints": [[500, "A"], [1500, "A"], [1500, "A"], [1700, None],
                                 [1760940000000000, "A"], [99000, "A"]]}])
    assert pbeast.read_updates("A.C.a.o", 1, 5) == [1500]
    server(body=[{"datapoints": [[1760940000000000, "A"]]}])
    assert pbeast.read_updates("A.C.a.o", 1760940000, 1760940001) == [1760940000000]
    server(body=[{"bad": 1}])
    assert code(pbeast.read_updates, "A.C.a.o", 1, 5) == "bad_response"
    server(body=[{"datapoints": []}, {"datapoints": []}])
    assert code(pbeast.read_updates, "A.C.a.o", 1, 5) == "ambiguous_series"


def test_pbeast_retry_on_transient_503_and_url_redaction(monkeypatch):
    """ISS-018, ISS-032: retries transient 503 and strips basic-auth userinfo from error.source."""
    monkeypatch.delenv("PBEAST_REPLAY", raising=False)
    monkeypatch.setenv("PBEAST_URL", "https://user:supersecret@example.cern.ch/api")
    calls = []

    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(503, text="<html><body>Busy</body></html>")
        return httpx.Response(200, json={"healthy": True})

    monkeypatch.setattr(pbeast, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    assert pbeast.health()["healthy"] is True and len(calls) == 2

    def fail_handler(req):
        return httpx.Response(500, text="<PRE>boom</PRE>")

    monkeypatch.setattr(pbeast, "_client", lambda: httpx.Client(transport=httpx.MockTransport(fail_handler)))
    with pytest.raises(PBeastError) as e:
        pbeast.health()
    assert "supersecret" not in (e.value.source or "") and e.value.detail == "boom"
    assert code(pbeast.get_json, "../../etc/passwd") == "bad_request"
