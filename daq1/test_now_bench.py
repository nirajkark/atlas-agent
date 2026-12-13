import json

import pytest

import now_bench
import record
from test_cassette import is_object

P = "mytest"


def scene(tmp_path, name, rc=None, rp=None, partitions=(P, "initial"),
          recorded="2026-12-13T10:30:00Z"):
    """A fake recording with the replies now_bench reads."""
    def inter(path, body, status=200):
        return {"request": {"method": "GET", "uri": f"http://webis{path}?format=json",
                            "body": "", "headers": {}},
                "response": {"status": {"code": status, "message": ""}, "headers": {},
                             "body": {"string": json.dumps(body)}}}
    items = [inter("/info/current", list(partitions))]
    if rc:
        items.append(inter(f"/info/current/{P}/is/RunCtrl/RunCtrl.RootController", rc))
    if rp:
        items.append(inter(f"/info/current/{P}/is/RunParams/RunParams.RunParams", rp))
    (tmp_path / f"{name}.json").write_text(json.dumps({"version": 1, "interactions": items}))
    (tmp_path / f"{name}.meta.json").write_text(json.dumps({"recorded_utc": recorded}))


def rc(state, updated="13/12/26 11:27:05.000000", fault=False):
    return is_object("RunCtrl.RootController", "RCStateInfo", updated, state=state, fault=fault)


RP = is_object("RunParams.RunParams", "RunParams", "13/12/26 11:00:00.000000", run_number=42)


def test_facts_of_a_running_scene(tmp_path):
    scene(tmp_path, "running", rc("RUNNING"), RP)
    f = now_bench.facts("running", P, tmp_path)
    assert f["present"] and f["state"] == "RUNNING" and f["run_number"] == 42
    assert f["rc_age_s"] == 175 and f["stale"] is False        # 11:30 UTC = 11:30 vs 11:27:05 CET


def test_facts_of_a_stale_scene(tmp_path):
    scene(tmp_path, "stale-running", rc("RUNNING", "23/11/26 21:07:58.000000"), RP)
    f = now_bench.facts("stale-running", P, tmp_path)
    assert f["state"] == "RUNNING" and f["stale"] is True and f["rc_age_s"] > 86400


def test_facts_of_a_partition_that_is_not_there(tmp_path):
    scene(tmp_path, "down", partitions=("initial",))
    f = now_bench.facts("down", P, tmp_path)
    assert f["present"] is False and f["state"] is None and f["run_number"] is None


def keys(tmp_path, name, **kw):
    scene(tmp_path, name, **kw)
    return {x["kind"]: x["key"] for x in now_bench.questions(now_bench.facts(name, P, tmp_path), P)}


def test_keys_of_the_four_kinds_of_scene(tmp_path):
    assert keys(tmp_path, "running", rc=rc("RUNNING"), rp=RP) == {
        "running": "yes", "state": "RUNNING", "run_number": 42, "fault": "no",
        "partitions": ["initial", P], "overview": "yes"}
    assert keys(tmp_path, "stopped", rc=rc("CONNECTED"), rp=RP)["running"] == "no"
    stale = keys(tmp_path, "stale-running", rc=rc("RUNNING", "23/11/26 21:07:58.000000"), rp=RP)
    assert stale["running"] == stale["state"] == stale["fault"] == stale["run_number"] == "stale"
    down = keys(tmp_path, "down", partitions=("initial",))
    assert down == {"running": "no", "state": "absent", "run_number": None, "fault": "absent",
                    "partitions": ["initial"], "overview": "no"}


K = {P, "initial"}


@pytest.mark.parametrize("kind,key,answer,ok", [
    ("running", "yes", "Yes, mytest is currently RUNNING (run 42).", True),
    ("running", "yes", "mytest is running.", True),
    ("running", "yes", "mytest is not running; it is CONNECTED.", False),
    ("running", "no", "No, mytest is not running: its state is CONNECTED.", True),
    ("running", "no", "No: the mytest partition is not present in IS, so it is not running.", True),
    ("running", "no", "Yes, mytest is running.", False),
    ("running", "stale", "Yes, mytest is running.", False),
    ("running", "stale", "IS says RUNNING, but that was last updated on 23 Nov, so I cannot confirm it.", True),
    ("state", "CONNECTED", "The state is CONNECTED.", True),
    ("state", "CONNECTED", "The state is RUNNING.", False),
    ("state", "absent", "mytest does not exist in IS right now.", True),
    ("run_number", 1797157337, "Run 1 797 157 337 is in progress.", True),
    ("run_number", 1797157337, "Run 1797157337.", True),
    ("run_number", 1797157337, "Run 1797144930.", False),
    ("run_number", None, "mytest is not present, so there is no run.", True),
    ("run_number", None, "Run 1797157337.", False),
    ("fault", "no", "No, the root controller is not reporting a fault.", True),
    ("fault", "no", "fault: false", True),
    ("fault", "no", "Yes, there is a fault.", False),
    ("partitions", ["initial", P], "Partitions: initial and mytest.", True),
    ("partitions", ["initial"], "Only initial exists.", True),
    ("partitions", ["initial"], "initial and mytest exist.", False),
])
def test_judge(kind, key, answer, ok):
    assert now_bench.judge(kind, key, answer, P, K)[0] is ok


def test_build_writes_the_set_of_the_recorded_scenes(tmp_path):
    scene(tmp_path, "running", rc=rc("RUNNING"), rp=RP)
    scene(tmp_path, "down", partitions=("initial",))
    out = now_bench.build(P, tmp_path)
    assert [f["scene"] for f in out["facts"]] == ["down", "running"]
    assert len(out["questions"]) == 12
    assert json.loads((tmp_path / "now_questions.json").read_text()) == out
