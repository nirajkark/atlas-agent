import pytest

import cassette
import check_cassette
import webis
from fake_webis import FakeWebis


@pytest.fixture
def fake(monkeypatch):
    f = FakeWebis({"/info/current": (200, ["ATLAS", "initial"])})
    monkeypatch.setattr(webis, "WEBIS_URL", f.url)
    yield f
    cassette.stop()
    f.close()


def record(path, calls):
    cassette.start(path, mode="once")
    for c in calls:
        try:
            c()
        except webis.WebisError:
            pass
    cassette.stop()


def test_interactions_reads_path_status_and_body(fake, tmp_path):
    tape = tmp_path / "s.json"
    record(tape, [webis.list_partitions, lambda: webis.list_servers("NOPE")])
    got = check_cassette.interactions(tape)
    assert got[0] == {"path": "/info/current", "query": "format=json", "status": 200,
                      "body": ["ATLAS", "initial"]}
    assert got[1]["status"] == 404 and got[1]["body"]["error"] == "invalid_object"


from test_cassette import is_object


def rec(body, status=200):
    return {"path": "/p", "query": "format=json", "status": status, "body": body}


RC = dict(state="RUNNING", fault=False, rate=100.0)


def test_identical_replies_are_the_same():
    o = is_object("RunCtrl.RootController", "RCStateInfo", "t1", **RC)
    assert check_cassette.compare(rec(o), rec(o))["kind"] == "same"


def test_counters_and_update_times_moving_is_normal():
    a = is_object("RunCtrl.RootController", "RCStateInfo", "t1", **RC)
    b = is_object("RunCtrl.RootController", "RCStateInfo", "t2", **{**RC, "rate": 101.5})
    assert check_cassette.compare(rec(a), rec(b)) == {"kind": "moved", "why": "",
                                                      "moved": ["rate", "updated"]}


def test_a_changed_run_state_is_a_real_difference():
    a = is_object("RunCtrl.RootController", "RCStateInfo", "t1", **RC)
    b = is_object("RunCtrl.RootController", "RCStateInfo", "t2", **{**RC, "state": "CONNECTED"})
    out = check_cassette.compare(rec(a), rec(b))
    assert out["kind"] == "differs" and "state: 'RUNNING' -> 'CONNECTED'" in out["why"]


def test_status_structure_and_listing_changes_are_real_differences():
    o = is_object("X.Y", "T", "t", a=1)
    assert check_cassette.compare(rec(o), rec({"error": "invalid_object"}, 404))["kind"] == "differs"
    assert check_cassette.compare(rec(o), rec(is_object("X.Y", "T", "t", b=1)))["kind"] == "differs"
    assert check_cassette.compare(rec(["ATLAS"]), rec(["ATLAS", "new"]))["kind"] == "differs"
    srv = [{"name": "RunCtrl", "time": "t1"}]
    assert check_cassette.compare(rec(srv), rec([{"name": "RunCtrl", "time": "t2"}]))["kind"] == "moved"


def test_the_same_error_is_the_same():
    e = {"error": "invalid_partition", "error_description": "no X"}
    assert check_cassette.compare(rec(e, 404), rec({**e, "error_description": "no X!"}, 404))["kind"] == "same"


def test_fetch_asks_live_webis_the_recorded_request(fake, tmp_path):
    tape = tmp_path / "s.json"
    record(tape, [webis.list_partitions])
    entry = check_cassette.interactions(tape)[0]
    live = check_cassette.fetch(fake.url, entry)
    assert live["status"] == 200 and live["body"] == ["ATLAS", "initial"]
    assert check_cassette.compare(entry, live)["kind"] == "same"


def test_fetch_reports_an_unreachable_webis():
    entry = {"path": "/info/current", "query": "format=json", "status": 200, "body": []}
    live = check_cassette.fetch("http://127.0.0.1:9", entry, timeout=1)
    assert live["status"] is None and live["error"]
