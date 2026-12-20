import asyncio

from fastmcp import Client

import server
import webis

URL = "http://127.0.0.1:8080/info/current/ATLAS/is/RunCtrl/RunCtrl.RootController"


def call(name: str, **kwargs):
    fn = getattr(server, name)
    return fn(**kwargs)


def test_no_pmg_tools_registered():
    async def names():
        async with Client(server.mcp) as c:
            return [t.name for t in await c.list_tools()]

    tool_names = asyncio.run(names())
    assert "trace_error_chain" not in tool_names
    assert "explain_tdaq_term" not in tool_names
    assert {"list_partitions", "list_is_servers", "list_is_objects", "read_is_object",
            "get_run_state", "get_controllers", "get_run_info", "get_run_timing",
            "get_event_counters", "get_partition_overview"} == set(tool_names)


def test_list_is_objects_requires_server_and_lists_available_servers(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])
    monkeypatch.setattr(
        webis,
        "list_servers",
        lambda p: [{"name": "RunCtrl", "host": "h1"}, {"name": "RunParams", "host": "h2"}],
    )

    r = call("list_is_objects", partition="atlas", server="")
    assert r["available"] is False
    assert r["reason"] == "server_required"
    assert r["partition"] == "ATLAS"
    assert r["available_servers"] == ["RunCtrl", "RunParams"]


def test_list_is_objects_case_insensitive_partition_and_server(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])
    monkeypatch.setattr(webis, "list_servers", lambda p: [{"name": "RunCtrl", "host": "h1"}])
    monkeypatch.setattr(
        webis,
        "list_objects",
        lambda p, s: [{"name": "RunCtrl.RootController", "type": "RCStateInfo", "time": "20/11/26 10:00:00"}],
    )

    r = call("list_is_objects", partition="atlas", server="runctrl")
    assert r["available"] is True
    assert r["partition"] == "ATLAS" and r["server"] == "RunCtrl"
    assert r["total"] == 1


def test_get_run_state_matches_partition_case_insensitively(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])
    monkeypatch.setattr(
        webis,
        "get_object",
        lambda p, s, o: {
            "name": f"{s}.{o}",
            "type": "RCStateInfo",
            "updated": "20/11/26 10:00:00.000000",
            "attributes": {"state": "RUNNING", "fault": False, "busy": False},
            "descriptions": {},
            "source": URL,
        },
    )

    r = call("get_run_state", partition="atlas")
    assert r["available"] is True
    assert r["partition"] == "ATLAS"
    assert r["state"] == "RUNNING" and r["running"] is True
    assert r["is_updated_time"]["cern_local"] == "2026-11-20 10:00:00 CET"


def test_list_partitions_include_states_parallel(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "test-01"])

    def fake_obj(p, s, o):
        if p == "initial":
            assert o == "DefaultRootController"
            return {"name": "RunCtrl.DefaultRootController", "type": "RCStateInfo",
                    "updated": "20/11/26 10:00:00", "attributes": {"state": "RUNNING", "fault": False},
                    "descriptions": {}, "source": URL}
        return {"name": "RunCtrl.RootController", "type": "RCStateInfo",
                "updated": "20/11/26 10:00:00", "attributes": {"state": "CONNECTED", "fault": False},
                "descriptions": {}, "source": URL}

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r = call("list_partitions", include_states=True)
    assert r["available"] is True
    assert [x["partition"] for x in r["running"]] == ["initial"]
    assert [x["partition"] for x in r["not_running"]] == ["test-01"]


def test_get_controllers_reports_faults_busy_and_slowest_transition(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(
        webis,
        "list_objects",
        lambda p, s: [
            {"name": "RunCtrl.RootController", "type": "RCStateInfo", "time": "20/11/26 10:00:00"},
            {"name": "RunCtrl.HLT", "type": "RCStateInfo", "time": "20/11/26 10:00:00"},
            {"name": "RunCtrl.LastStartTime", "type": "RunStartTime", "time": "20/11/26 10:00:00"},
        ],
    )

    def fake_obj(p, s, o):
        if o == "RootController":
            return {"name": "RunCtrl.RootController", "type": "RCStateInfo",
                    "updated": "20/11/26 10:00:00",
                    "attributes": {"state": "RUNNING", "busy": True, "fault": False,
                                   "transitionTime": 500, "currentTransitionName": "STOP",
                                   "lastTransitionName": "START"},
                    "descriptions": {}, "source": URL}
        return {"name": "RunCtrl.HLT", "type": "RCStateInfo",
                "updated": "20/11/26 10:00:00",
                "attributes": {"state": "RUNNING", "busy": False, "fault": True,
                               "transitionTime": 4200, "lastTransitionName": "START",
                               "errorReasons": ["BAD_HOST"], "badChildren": ["HLT-1"]},
                "descriptions": {}, "source": URL}

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r = call("get_controllers", partition="atlas")
    assert r["available"] is True and r["total_controllers"] == 2
    assert r["faulted_count"] == 1 and r["busy_count"] == 1
    assert r["slowest_transition"]["controller"] == "HLT"
    assert r["slowest_transition"]["transition_time"] == 4200

    busy_only = call("get_controllers", partition="atlas", only_busy=True)
    assert [c["controller"] for c in busy_only["controllers"]] == ["RootController"]


def test_transition_time_unit_comes_from_the_is_description(monkeypatch):
    """Live check: the model wrote "2177 s"; IS describes transitionTime in milliseconds."""
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial"])
    descr = {"transitionTime": "Time taken by the last transition in milliseconds"}
    obj = {"name": "RunCtrl.DefaultRootController", "type": "RCStateInfo",
           "updated": "20/11/26 10:00:00.000000", "source": URL,
           "attributes": {"state": "RUNNING", "transitionTime": 2177.0}, "descriptions": descr}
    monkeypatch.setattr(webis, "get_object", lambda p, s, o: obj)
    r = call("get_run_state", partition="initial")
    assert r["transition_time"] == 2177.0
    assert r["transition_time_unit"] == "ms" and r["transition_time_seconds"] == 2.177

    obj["descriptions"] = {}
    r = call("get_run_state", partition="initial")
    assert "transition_time_seconds" not in r
    assert r["transition_time_unit"].startswith("not stated by IS")


def test_unset_is_time_is_not_reported_as_1970(monkeypatch):
    """IS writes an unset time as epoch 0 without leading zeros: `1/1/70 01:00:00`."""
    for unset in ("1/1/70 01:00:00", "1/1/70 01:00:00.000000", "01/01/70 01:00:00", ""):
        assert server.is_time(unset) is None
        assert server.is_instant(unset) is None
    assert server.is_time("20/11/26 10:00:00") == "20/11/26 10:00:00"
    assert server.is_instant("2/3/26 10:00:00")["cern_local"] == "2026-03-02 10:00:00 CET"

    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(webis, "get_object", lambda p, s, o: {
        "name": "RunParams.RunParams", "type": "RunParams", "updated": "20/11/26 10:00:00",
        "attributes": {"run_number": 1, "timeSOR": "20/11/26 09:00:00", "timeEOR": "1/1/70 01:00:00"},
        "descriptions": {}, "source": URL})
    r = call("get_run_info", partition="ATLAS")
    assert r["start_of_run_time"]["cern_local"] == "2026-11-20 09:00:00 CET"
    assert r["end_of_run"] is None and r["end_of_run_time"] is None


def test_partition_absent_from_is_is_reported_as_unavailable(monkeypatch):
    """Absent partitions must return available=False (never synthesized as running=False)."""
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial"])

    def no_object(*a):
        raise AssertionError("an absent partition must not be queried")

    monkeypatch.setattr(webis, "get_object", no_object)
    for tool_name in ("get_run_state", "get_partition_overview"):
        r = call(tool_name, partition="ATLAS")
        assert r["available"] is False and r["reason"] == "partition_not_in_is"
        assert "running" not in r and r["requested"] == "ATLAS"
        assert r["available_partitions"] == ["initial"]

    # Other tools also refuse with partition_not_in_is and available_partitions.
    r = call("list_is_servers", partition="ATLAS")
    assert r["available"] is False and r["reason"] == "partition_not_in_is"

    # Empty or placeholder names are still asked for, never answered as "not running".
    for bad in ("", "example", "<partition>"):
        r = call("get_run_state", partition=bad)
        assert r["available"] is False and "running" not in r


def test_get_run_state_and_overview_handle_possessives_typos_and_gibberish(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS", "OLC"])
    monkeypatch.setattr(webis, "get_object", lambda p, s, o: _state_obj("RUNNING"))

    # Possessive wrapper normalizes cleanly to ATLAS
    r_pos = call("get_run_state", partition="ATLAS's")
    assert r_pos["available"] is True and r_pos["partition"] == "ATLAS"

    # Close typos return possible_typo with suggestions and never synthesize running=False
    for typo in ("ATLASs", "ATLS"):
        for tool_name in ("get_run_state", "get_partition_overview"):
            r = call(tool_name, partition=typo)
            assert r["available"] is False and r["reason"] == "possible_typo"
            assert r["suggestions"] == ["ATLAS"] and "running" not in r

    # Short non-matching inputs return partition_not_in_is with no running key
    for tool_name in ("get_run_state", "get_partition_overview"):
        r = call(tool_name, partition="4")
        assert r["available"] is False and r["reason"] == "partition_not_in_is"
        assert "running" not in r and "suggestions" not in r


def _state_obj(state):
    return {"name": "RunCtrl.RootController", "type": "RCStateInfo", "updated": "20/11/26 10:00:00",
            "attributes": {"state": state}, "descriptions": {}, "source": URL}


def test_run_state_header_and_physics_standby_mode_follow_atlas_js(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    r4p = {"value": True}

    def fake_obj(p, s, o):
        if o == "Ready4Physics":
            if r4p["value"] is None:
                raise webis.WebisError("not_found", "No such object", URL)
            return {"name": "RunParams.Ready4Physics", "type": "Ready4PhysicsInfo",
                    "updated": "20/11/26 10:00:00", "attributes": {"ready4physics": r4p["value"]},
                    "descriptions": {}, "source": URL}
        return _state_obj(state["value"])

    state = {"value": "RUNNING"}
    monkeypatch.setattr(webis, "get_object", fake_obj)

    r = call("get_run_state", partition="ATLAS")
    assert r["mode"] == "Physics" and r["header"] == "ATLAS is running in Physics mode"

    r4p["value"] = "False"
    r = call("get_run_state", partition="ATLAS")
    assert r["mode"] == "StandBy" and r["header"] == "ATLAS is running in StandBy mode"

    r4p["value"] = None   # not published, e.g. a local test partition: unknown, never guessed
    r = call("get_run_state", partition="ATLAS")
    assert r["mode"] is None and "unknown" in r["header"] and "not_found" in r["mode_note"]

    state["value"] = "CONFIGURED"
    r = call("get_run_state", partition="ATLAS")
    assert r["header"] == "ATLAS is not running (RC state=CONFIGURED)" and "mode" not in r

    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial"])
    r = call("get_run_state", partition="ATLAS")
    assert r["available"] is False and r["reason"] == "partition_not_in_is" and "running" not in r


def test_controller_counts_are_not_totals_when_only_some_controllers_were_read(monkeypatch):
    """A fault in controller 101 must not come back as "0 faulted"."""
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    names = [f"App{i:03d}" for i in range(server.MAX_CONTROLLERS + 1)]
    monkeypatch.setattr(webis, "list_objects", lambda p, s: [
        {"name": f"RunCtrl.{n}", "type": "RCStateInfo", "time": "20/11/26 10:00:00"} for n in names])

    def fake_obj(p, s, o):
        return {"name": f"RunCtrl.{o}", "type": "RCStateInfo", "updated": "20/11/26 10:00:00",
                "attributes": {"state": "RUNNING", "fault": o == names[-1], "busy": False},
                "descriptions": {}, "source": URL}

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r = call("get_controllers", partition="ATLAS")
    assert r["complete"] is False and r["checked"] == server.MAX_CONTROLLERS
    assert r["faulted_count"] is None and r["faulted_in_checked"] == 0
    assert "not totals" in r["note"]

    r = call("get_controllers", partition="ATLAS", name_contains=names[-1])
    assert r["complete"] is True and r["faulted_count"] == 1


def test_parallel_daq1_tools_record_worker_webis_queries(monkeypatch):
    from tdaq_common import servers as common_servers

    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])

    def fake_obj(p, s, o):
        common_servers.record_query("webis", f"http://127.0.0.1:8080/info/current/{p}/is/{s}/{s}.{o}?format=json")
        return _state_obj("RUNNING")

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r_parts = call("list_partitions", include_states=True)
    part_urls = sorted(q["url"] for q in r_parts.get("_debug_queries", []))
    assert len(part_urls) == 2
    assert any("/ATLAS/" in u for u in part_urls) and any("/initial/" in u for u in part_urls)

    monkeypatch.setattr(
        webis,
        "list_objects",
        lambda p, s: [
            {"name": "RunCtrl.RootController", "type": "RCStateInfo", "time": "20/11/26 10:00:00"},
            {"name": "RunCtrl.HLT", "type": "RCStateInfo", "time": "20/11/26 10:00:00"},
        ],
    )
    r_ctls = call("get_controllers", partition="ATLAS")
    ctl_urls = sorted(q["url"] for q in r_ctls.get("_debug_queries", []))
    assert len(ctl_urls) == 2
    assert any("RunCtrl.HLT" in u for u in ctl_urls) and any("RunCtrl.RootController" in u for u in ctl_urls)
