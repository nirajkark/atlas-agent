import cassette


def test_recorder_matches_without_host_or_port():
    r = cassette.recorder()
    assert tuple(r.match_on) == ("method", "path", "query")
    assert r.record_mode == "none" and r.serializer == "json"


def test_a_request_may_be_replayed_more_than_once():
    assert cassette.CASSETTE_OPTIONS["allow_playback_repeats"] is True


def test_scrub_request_removes_the_address_and_headers():
    from vcr.request import Request
    r = Request("GET", "http://127.0.0.1:8081/info/current/ATLAS/is?format=json", None,
                {"User-Agent": "python-httpx", "Host": "127.0.0.1:8081"})
    out = cassette.scrub_request(r)
    assert out.uri == "http://webis/info/current/ATLAS/is?format=json"
    assert dict(out.headers) == {}


def test_scrub_response_keeps_only_the_content_type():
    resp = {"status": {"code": 200}, "body": {"string": "[]"},
            "headers": {"Content-Type": ["application/json"], "Server": ["webis on host-x"],
                        "Set-Cookie": ["s=1"], "Date": ["Sun, 13 Dec 2026"]}}
    assert cassette.scrub_response(resp)["headers"] == {"Content-Type": ["application/json"]}


def test_replay_of_a_missing_file_is_active_and_says_why(tmp_path):
    assert cassette.start(tmp_path / "nothing.json") is False
    assert cassette.active() and cassette.problem() == "recording not found: nothing.json"
    cassette.stop()
    assert not cassette.active() and cassette.problem() == ""


def test_fake_webis_answers_and_counts():
    import httpx
    from fake_webis import FakeWebis
    fake = FakeWebis({"/info/current": (200, ["ATLAS"])})
    try:
        assert httpx.get(fake.url + "/info/current").json() == ["ATLAS"]
        assert httpx.get(fake.url + "/nope").status_code == 404
        assert fake.hits == ["/info/current", "/nope"]
    finally:
        fake.close()


# --- record from a fake Webis, replay without it -------------------------------------------------

import pytest

import webis
from fake_webis import FakeWebis

ROUTES = {
    "/info/current": (200, ["ATLAS", "initial"]),
    "/info/current/ATLAS/is": (200, [{"name": "RunCtrl", "owner": "x", "host": "h", "pid": 1,
                                      "time": "t", "ctime": "c"}]),
}


@pytest.fixture
def fake(monkeypatch):
    f = FakeWebis(ROUTES)
    monkeypatch.setattr(webis, "WEBIS_URL", f.url)
    yield f
    cassette.stop()
    f.close()


def record(path, calls):
    cassette.start(path, mode="once")
    out = [c() for c in calls]
    cassette.stop()
    return out


def test_record_then_replay_without_webis(fake, tmp_path):
    tape = tmp_path / "scene.json"
    live = record(tape, [webis.list_partitions, lambda: webis.list_servers("ATLAS")])
    assert tape.is_file() and len(fake.hits) == 2
    fake.close()                                     # Webis gone
    cassette.start(tape)
    assert [webis.list_partitions(), webis.list_servers("ATLAS")] == live
    assert len(fake.hits) == 2                       # replay did not reach it


def test_a_request_not_in_the_recording_is_not_recorded(fake, tmp_path):
    tape = tmp_path / "scene.json"
    record(tape, [webis.list_partitions])
    cassette.start(tape)
    with pytest.raises(webis.WebisError) as e:
        webis.list_servers("ATLAS")                  # never recorded
    assert e.value.code == "not_recorded"
    assert len(fake.hits) == 1                       # and Webis was not asked


def test_replay_does_not_depend_on_the_webis_address(fake, tmp_path, monkeypatch):
    tape = tmp_path / "scene.json"
    live = record(tape, [webis.list_partitions])
    monkeypatch.setattr(webis, "WEBIS_URL", "http://127.0.0.1:9")   # another tunnel port
    cassette.start(tape)
    assert webis.list_partitions() == live[0]


def test_the_same_request_can_be_replayed_many_times(fake, tmp_path):
    tape = tmp_path / "scene.json"
    live = record(tape, [webis.list_partitions])
    cassette.start(tape)
    assert [webis.list_partitions() for _ in range(3)] == live * 3


def test_webis_errors_are_recorded_and_replayed_as_the_same_error(fake, tmp_path):
    fake.routes["/info/current/GONE/is"] = (404, {"error": "invalid_partition",
                                                  "error_description": "no partition GONE"})
    tape = tmp_path / "scene.json"

    def ask():
        try:
            webis.list_servers("GONE")
        except webis.WebisError as e:
            return e.code, e.description
    live = record(tape, [ask])
    fake.close()
    cassette.start(tape)
    assert ask() == live[0] == ("invalid_partition", "no partition GONE")


def test_the_cassette_file_holds_no_address_or_server_headers(fake, tmp_path):
    tape = tmp_path / "scene.json"
    record(tape, [webis.list_partitions])
    text = tape.read_text()
    port = fake.url.rsplit(":", 1)[1]
    assert "127.0.0.1" not in text and port not in text and "fake-webis" not in text
    assert "http://webis/info/current" in text


def test_a_missing_cassette_never_falls_back_to_live_webis(fake, tmp_path):
    cassette.start(tmp_path / "typo.json")
    with pytest.raises(webis.WebisError) as e:
        webis.list_partitions()
    assert e.value.code == "not_recorded" and "typo.json" in e.value.description
    assert fake.hits == []


# --- through a DAQ-1 tool -------------------------------------------------------------------------

def is_object(name, is_type, updated, **attrs):
    """An IS object in Webis's array format."""
    return [name, is_type, updated, *({"name": k, "descr": "", "type": "", "range": "",
                                        "value": v} for k, v in attrs.items())]


def test_a_tool_answers_the_same_from_the_recording(fake, tmp_path):
    import asyncio
    from fastmcp import Client
    import server
    fake.routes["/info/current/mytest/is/RunCtrl/RunCtrl.RootController"] = (200, is_object(
        "RunCtrl.RootController", "RCStateInfo", "13/12/26 11:00:00.000000", state="RUNNING",
        busy=False, fault=False, transitioning=False, errorReasons=[], badChildren=[],
        lastTransitionName="START"))

    def state():
        async def go():
            async with Client(server.mcp) as c:
                return (await c.call_tool("get_run_state", {"partition": "mytest"})).data
        return asyncio.run(go())
    tape = tmp_path / "running.json"
    live = record(tape, [state])[0]
    assert live["running"] is True
    fake.close()
    cassette.start(tape)
    assert state() == live


def test_a_tool_reports_not_recorded_never_not_running(fake, tmp_path):
    import asyncio
    from fastmcp import Client
    import server
    tape = tmp_path / "empty.json"
    record(tape, [webis.list_partitions])           # a scene without the partition's objects
    cassette.start(tape)

    async def go():
        async with Client(server.mcp) as c:
            return (await c.call_tool("get_run_state", {"partition": "mytest"})).data
    out = asyncio.run(go())
    assert out["available"] is False and out["reason"] == "not_recorded"
    assert out["running"] is None                    # unknown, never "not running"


def test_daq1_reads_the_clock_only_through_clock_py():
    """So a replay answers the same on any day: clock.now() is the recording time there."""
    import pathlib
    import re
    here = pathlib.Path(__file__).parent
    for name in ("server.py", "webis.py", "cassette.py"):
        text = (here / name).read_text()
        assert not re.search(r"\b(datetime\.now|datetime\.utcnow|time\.time|date\.today)\(",
                             text), name


def test_the_agent_passes_the_replay_setting_to_its_server(monkeypatch):
    import agent
    monkeypatch.setenv("WEBIS_REPLAY", "/somewhere/scene.json")
    monkeypatch.setenv("AIGW_API_KEY", "secret")
    env = agent.server_transport().env
    assert env["WEBIS_REPLAY"] == "/somewhere/scene.json" and "AIGW_API_KEY" not in env


def test_a_replay_knows_when_its_scene_was_recorded(fake, tmp_path):
    import json
    from datetime import datetime, timezone
    tape = tmp_path / "scene.json"
    record(tape, [webis.list_partitions])
    cassette.start(tape)
    assert cassette.recorded_at() is None                     # no summary yet
    (tmp_path / "scene.meta.json").write_text(json.dumps({"recorded_utc": "2026-12-13T10:30:45Z"}))
    cassette.start(tape)
    assert cassette.recorded_at() == datetime(2026, 12, 13, 10, 30, 45, tzinfo=timezone.utc)
    cassette.stop()
    assert cassette.recorded_at() is None


def test_clock_is_the_recording_time_in_a_replay(fake, tmp_path):
    import json
    from datetime import datetime, timezone
    import clock
    live = clock.now()
    assert live is not None and abs((datetime.now(timezone.utc) - live).total_seconds()) < 5
    tape = tmp_path / "scene.json"
    record(tape, [webis.list_partitions])
    cassette.start(tape)
    assert clock.now() is None                               # replay without a recording time
    (tmp_path / "scene.meta.json").write_text(json.dumps({"recorded_utc": "2026-12-13T10:30:45Z"}))
    cassette.start(tape)
    assert clock.now() == datetime(2026, 12, 13, 10, 30, 45, tzinfo=timezone.utc)
