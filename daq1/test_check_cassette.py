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


def scene(fake, tmp_path):
    fake.routes["/info/current/P/is/RunCtrl/RunCtrl.RootController"] = (
        200, is_object("RunCtrl.RootController", "RCStateInfo", "t1", **RC))
    tape = tmp_path / "s.json"
    record(tape, [webis.list_partitions,
                  lambda: webis.get_object("P", "RunCtrl", "RootController")])
    return tape


def test_a_steady_scene_is_faithful_even_when_counters_move(fake, tmp_path):
    tape = scene(fake, tmp_path)
    fake.routes["/info/current/P/is/RunCtrl/RunCtrl.RootController"] = (
        200, is_object("RunCtrl.RootController", "RCStateInfo", "t2", **{**RC, "rate": 99.0}))
    out = check_cassette.check(tape, fake.url)
    assert out["faithful"] and out["counts"] == {"same": 1, "moved": 1}
    assert ("rate", 1) in out["moved_most"]


def test_a_changed_state_makes_the_scene_unfaithful(fake, tmp_path):
    tape = scene(fake, tmp_path)
    fake.routes["/info/current/P/is/RunCtrl/RunCtrl.RootController"] = (
        200, is_object("RunCtrl.RootController", "RCStateInfo", "t2", **{**RC, "fault": True}))
    out = check_cassette.check(tape, fake.url)
    assert not out["faithful"] and "fault: False -> True" in out["differs"][0]["why"]


def test_unreachable_webis_is_not_called_faithful(fake, tmp_path):
    tape = scene(fake, tmp_path)
    out = check_cassette.check(tape, "http://127.0.0.1:9")
    assert not out["faithful"] and out["counts"] == {"unreachable": 2}


def test_a_sample_checks_only_n_requests(fake, tmp_path):
    tape = scene(fake, tmp_path)
    assert check_cassette.check(tape, fake.url, n=1)["checked"] == 1


def test_command_line_writes_a_report_and_sets_the_exit_code(fake, tmp_path, capsys):
    import json
    tape = scene(fake, tmp_path)
    tape.rename(tmp_path / "running.json")
    assert check_cassette.main(["--scene", "running"], tmp_path) == 0
    rep = json.loads((tmp_path / "running.check.json").read_text())
    assert rep["faithful"] and rep["scene"] == "running"
    assert "FAITHFUL" in capsys.readouterr().out
    fake.routes["/info/current"] = (200, ["ATLAS"])           # a partition went away
    assert check_cassette.main(["--scene", "running"], tmp_path) == 1


def test_command_line_needs_a_recording_and_live_webis(monkeypatch, tmp_path):
    assert check_cassette.main(["--scene", "nothing"], tmp_path) == 2
    monkeypatch.setenv("WEBIS_REPLAY", "x.json")
    assert check_cassette.main(["--scene", "nothing"], tmp_path) == 2


def test_offline_check_replays_every_recorded_reply_unchanged(fake, tmp_path):
    tape = scene(fake, tmp_path)
    fake.close()                                              # no Webis needed
    out = check_cassette.offline_check(tape)
    assert out == {"checked": 2, "faithful": True, "differs": []}


def test_offline_command_line(fake, tmp_path):
    tape = scene(fake, tmp_path)
    tape.rename(tmp_path / "running.json")
    assert check_cassette.main(["--scene", "running", "--offline"], tmp_path) == 0
    assert check_cassette.main(["--scene", "nothing", "--offline"], tmp_path) == 2


def test_passing_pmg_self_tests_in_a_listing_are_normal():
    host = "h" + "1.example"
    base = [{"name": f"PMG.{host}|ROS@RunControlApplication:ROS-1"}]
    tests = [{"name": f"PMG.{host}|DF@IPCServiceApplication:TestRCAppRunning:test_app_pmg"},
             {"name": f"PMG.{host}|{host}@Computer:TestPMG:test_dummy"}]
    assert check_cassette.compare(rec(base), rec(base + tests))["kind"] == "moved"


def test_only_pmg_self_tests_are_ignored():
    host = "h" + "1.example"
    base = [{"name": f"PMG.{host}|ROS@RunControlApplication:ROS-1"}]
    new_app = [{"name": f"PMG.{host}|ROS@RunControlApplication:ROS-2"}]
    not_pmg = [{"name": "DF.X:TestRCAppRunning:test_app_pmg"}]
    assert check_cassette.compare(rec(base), rec(base + new_app))["kind"] == "differs"
    assert check_cassette.compare(rec(base), rec(base + not_pmg))["kind"] == "differs"


def test_a_pmg_self_test_object_that_went_away_is_normal():
    host = "h" + "1.example"
    path = f"/info/current/P/is/PMG/PMG.{host}%7C{host}%40Computer:TestPMG:test_dummy"
    recorded = {"path": path, "query": "format=json", "status": 200, "body": ["x", "t", "u"]}
    live = {**recorded, "status": 404, "body": {"error": "invalid_object"}}
    assert check_cassette.compare(recorded, live)["kind"] == "moved"
    other = {**recorded, "path": f"/info/current/P/is/PMG/PMG.{host}%7CROS%40App:ROS-1"}
    assert check_cassette.compare(other, {**other, "status": 404, "body": {}})["kind"] == "differs"
