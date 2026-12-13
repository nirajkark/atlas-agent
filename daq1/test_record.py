import pytest

import record



@pytest.fixture(autouse=True)
def _clock_at_the_sample_data(monkeypatch):
    """The fake root controller here was updated on 13/12/26 at 11:00 CET. Without this the staleness rule (server.STALE_AFTER_S) would, correctly, call
    them stale on any later day."""
    from datetime import datetime, timezone
    import clock
    t = datetime.strptime("2026-12-13T10:02:00Z", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: t)

def test_scene_path_and_names(tmp_path):
    assert record.scene_path("running", tmp_path) == tmp_path / "running.json"
    for bad in ("../x", "Running", "a/b", "", "x" * 50):
        with pytest.raises(ValueError):
            record.scene_path(bad, tmp_path)


def test_an_existing_scene_is_not_recorded_over_without_force(tmp_path):
    p = tmp_path / "running.json"
    p.write_text("{}")
    with pytest.raises(FileExistsError):
        record.fresh(p)
    record.fresh(p, force=True)
    assert not p.exists()


def test_the_plan_covers_every_daq1_tool():
    import asyncio
    from fastmcp import Client
    import server

    async def names():
        async with Client(server.mcp) as c:
            return {t.name for t in await c.list_tools()}
    planned = {t for t, _ in record.tool_plan("mytest")} | set(record.EXPLORE_TOOLS)
    assert planned == asyncio.run(names())


def test_the_plan_also_reads_the_beam_from_initial():
    plan = record.tool_plan("mytest")
    assert ("get_beam_status", {"partition": "initial"}) in plan
    assert ("list_partitions", {"include_states": True}) in plan
    assert plan.count(("get_beam_status", {"partition": "initial"})) == 1
    assert record.tool_plan("initial").count(("get_beam_status", {"partition": "initial"})) == 1


# --- against a fake Webis --------------------------------------------------------------------------

import asyncio

import cassette
import webis
from fake_webis import FakeWebis
from test_cassette import is_object

PART = "mytest"


def routes():
    rc = is_object("RunCtrl.RootController", "RCStateInfo", "13/12/26 11:00:00.000000",
                   state="RUNNING", busy=False, fault=False, transitioning=False,
                   errorReasons=[], badChildren=[], lastTransitionName="START")
    rp = is_object("RunParams.RunParams", "RunParams", "13/12/26 10:00:00.000000",
                   run_number=1234, run_type="Physics")
    return {
        "/info/current": (200, [PART, "initial"]),
        f"/info/current/{PART}/is": (200, [{"name": "RunCtrl", "owner": "o", "host": "h",
                                            "pid": 1, "time": "t", "ctime": "c"}]),
        f"/info/current/{PART}/is/RunCtrl": (200, [{"name": "RunCtrl.RootController",
                                                    "type": "RCStateInfo", "time": "t"}]),
        f"/info/current/{PART}/is/RunCtrl/RunCtrl.RootController": (200, rc),
        f"/info/current/{PART}/is/RunParams/RunParams.RunParams": (200, rp),
    }


@pytest.fixture
def fake(monkeypatch):
    f = FakeWebis(routes())
    monkeypatch.setattr(webis, "WEBIS_URL", f.url)
    yield f
    cassette.stop()
    f.close()


def run(coro_fn):
    from fastmcp import Client
    import server

    async def go():
        async with Client(server.mcp) as c:
            return await coro_fn(c)
    return asyncio.run(go())


def test_run_calls_keeps_every_answer(fake):
    out = run(lambda c: record.run_calls(c, record.tool_plan(PART)))
    by = {(o["tool"], o["args"].get("partition")): o["result"] for o in out}
    assert by[("get_run_state", PART)]["running"] is True
    assert by[("get_run_info", PART)]["run_number"] == 1234
    assert by[("get_event_counters", PART)]["available"] is False     # not published: kept too
    assert len(out) == len(record.tool_plan(PART)) and fake.hits


def test_explore_reads_every_server_and_its_objects(fake):
    calls, skipped = run(lambda c: record.explore(c, PART))
    tools = [(c["tool"], c["args"].get("server"), c["args"].get("object_name")) for c in calls]
    assert ("list_is_objects", "RunCtrl", None) in tools
    assert ("read_is_object", "RunCtrl", "RunCtrl.RootController") in tools
    assert skipped == {}


def test_explore_caps_objects_per_server_and_says_how_many_were_left_out(fake):
    many = [{"name": f"RunCtrl.App{i}", "type": "RCStateInfo", "time": "t"} for i in range(5)]
    fake.routes[f"/info/current/{PART}/is/RunCtrl"] = (200, many)
    calls, skipped = run(lambda c: record.explore(c, PART, max_objects=2))
    assert sum(c["tool"] == "read_is_object" for c in calls) == 2
    assert skipped == {"RunCtrl": 3}


def test_a_recorded_scene_replays_every_call_offline(fake, tmp_path):
    tape = tmp_path / "running.json"
    live = asyncio.run(record.record_scene(tape, PART, gap=None))
    assert tape.is_file()
    fake.close()
    cassette.start(tape)
    again = run(lambda c: record.run_calls(c, [(x["tool"], x["args"]) for x in live["calls"]]))
    assert [x["result"] for x in again] == [x["result"] for x in live["calls"]]


def test_a_filtered_object_list_replays_from_the_full_listing(fake, tmp_path):
    tape = tmp_path / "running.json"
    asyncio.run(record.record_scene(tape, PART, gap=None))
    fake.close()
    cassette.start(tape)
    out = run(lambda c: record.run_calls(c, [("list_is_objects", {
        "partition": PART, "server": "RunCtrl", "name_contains": "Root", "limit": 5})]))
    assert out[0]["result"]["total"] == 1


def test_two_takes_of_a_steady_scene_agree(fake):
    a = run(lambda c: record.take(c, PART))
    b = run(lambda c: record.take(c, PART))
    assert record.stable(a, PART)["state"] == "RUNNING"
    assert record.stable(a, PART)["run_number"] == 1234
    assert record.changed(a, b, PART) == []


def test_a_state_change_between_takes_is_found(fake):
    a = run(lambda c: record.take(c, PART))
    rc = is_object("RunCtrl.RootController", "RCStateInfo", "13/12/26 11:01:00.000000",
                   state="CONNECTED", busy=False, fault=False, transitioning=False,
                   errorReasons=[], badChildren=[], lastTransitionName="STOP")
    fake.routes[f"/info/current/{PART}/is/RunCtrl/RunCtrl.RootController"] = (200, rc)
    b = run(lambda c: record.take(c, PART))
    diff = record.changed(a, b, PART)
    assert "state: 'RUNNING' -> 'CONNECTED'" in diff and "running: True -> False" in diff


def test_a_steady_scene_passes_the_check_and_is_kept(fake, tmp_path):
    tape = tmp_path / "running.json"
    out = asyncio.run(record.record_scene(tape, PART, gap=0))
    assert tape.is_file() and out["checked_after"] == 0


def test_a_scene_that_changed_while_recording_is_deleted(fake, tmp_path, monkeypatch):
    tape = tmp_path / "running.json"
    real_sleep = asyncio.sleep

    async def stop_the_run(_):              # the run stops during the gap
        rc = is_object("RunCtrl.RootController", "RCStateInfo", "13/12/26 11:01:00.000000",
                       state="CONNECTED", busy=False, fault=False, transitioning=False,
                       errorReasons=[], badChildren=[], lastTransitionName="STOP")
        fake.routes[f"/info/current/{PART}/is/RunCtrl/RunCtrl.RootController"] = (200, rc)
        await real_sleep(0)
    monkeypatch.setattr(asyncio, "sleep", stop_the_run)
    with pytest.raises(record.SceneChanged, match="RUNNING' -> 'CONNECTED"):
        asyncio.run(record.record_scene(tape, PART, gap=1))
    assert not tape.exists()


def test_summary_of_a_scene_has_no_address(fake, tmp_path):
    import json
    out = asyncio.run(record.record_scene(tmp_path / "running.json", PART, gap=0))
    meta = record.summary("running", PART, out)
    assert meta["stable"]["state"] == "RUNNING" and meta["tool_calls"] == len(out["calls"])
    assert meta["checked_after_seconds"] == 0 and meta["recorded_utc"].endswith("Z")
    text = json.dumps(meta)
    assert "127.0.0.1" not in text and fake.url.rsplit(":", 1)[1] not in text
    assert record.meta_path(tmp_path / "running.json").name == "running.meta.json"


def test_command_line_records_a_scene_and_its_summary(fake, tmp_path, capsys):
    import json
    assert record.main(["--scene", "running", "--partition", PART, "--gap", "0"], tmp_path) == 0
    assert (tmp_path / "running.json").is_file()
    meta = json.loads((tmp_path / "running.meta.json").read_text())
    assert meta["scene"] == "running" and meta["stable"]["running"] is True
    assert meta["replay_serves_all"] is True
    assert "running.json:" in capsys.readouterr().out
    assert record.main(["--scene", "running", "--partition", PART], tmp_path) == 2   # no overwrite


def test_command_line_refuses_to_record_while_replaying(monkeypatch, tmp_path):
    monkeypatch.setenv("WEBIS_REPLAY", "x.json")
    assert record.main(["--scene", "running", "--partition", PART], tmp_path) == 2
    assert not (tmp_path / "running.json").exists()


def test_hostname_like_names_are_counted_not_listed(tmp_path):
    import json
    host = "pc" + "-tdq-01"                 # built here so this file holds no hostname pattern
    p = tmp_path / "x.json"
    p.write_text(json.dumps({"host": host, "h2": host.upper(), "other": "box.cern" + ".ch",
                             "x": "ATLAS"}))
    assert record.host_like_count(p) == 2
