import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp import Client

import pbeast
import server as srv
from errors import PBeastError

MS0 = 1760940000000        # 2025-10-20 08:00:00 CEST


def call(tool, **args):
    async def go():
        async with Client(srv.mcp) as c:
            return (await c.call_tool(tool, args)).data
    return asyncio.run(go())


def tools():
    async def go():
        async with Client(srv.mcp) as c:
            return await c.list_tools()
    return asyncio.run(go())


def test_all_tools_are_read_only_and_described():
    for t in tools():
        assert t.annotations.read_only_hint is True and t.description


def test_health(server):
    server(body={"healthy": True, "servers": [{"name": "a"}]})
    assert call("pbeast_health", list_servers=True) == {"available": True, "healthy": True,
                                                        "servers": ["a"]}


def test_health_login_redirect(server):
    server(status=302, text="", headers={"location": "https://auth.cern.ch"})
    r = call("pbeast_health")
    assert r["available"] is False and r["reason"] == "auth_required"


def test_list_partitions_filter(server):
    server(body={"list": ["ATLAS", "initial"]})
    assert call("list_partitions", name_contains="atl")["names"] == ["ATLAS"]


def test_truncated_listing_is_flagged(server):
    server(body={"list": [f"C{i}" for i in range(5000)]})
    r = call("list_classes", partition="ATLAS")
    assert len(r["names"]) == 100 and r["truncated"] is True


def test_list_objects_window_is_labelled(server):
    server(body={"list": ["RunCtrl.RootController"]})
    r = call("list_objects", partition="ATLAS", is_class="RCStateInfo", attribute="state",
             start="2025-10-20T08:00", end="2025-10-20T09:00", timezone="CERN")
    assert r["from"]["cern_local"] == "2025-10-20 08:00:00 CEST"


def test_list_objects_refuses_a_day(server):
    server(body={"list": []})
    r = call("list_objects", partition="A", is_class="C", attribute="a",
             start="2025-10-20T00:00Z", end="2025-10-21T00:00Z")
    assert r["reason"] == "window_too_large" and server.seen == []   # nothing was queried


def body(*pts):
    return [{"label": "o", "tags": {}, "datapoints": [[MS0 + int(s * 1000), v] for s, v in pts]}]


def test_loader_records_provenance(server):
    server(body=body((0.5, "RUNNING")))
    t = datetime(2025, 10, 20, 6, tzinfo=timezone.utc)
    segs, src = srv._load("ATLAS", "RCStateInfo", "state", "RunCtrl.RootController", t,
                          t + timedelta(hours=1))
    assert segs[0].value == "RUNNING" and src["points"] == 1
    assert src["series"] == "ATLAS.RCStateInfo.state.RunCtrl.RootController"


PDF = dict(partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")


def test_reference_example(server):
    """Not running at 08:00; entered RUNNING at 08:16:30 CERN local time (made-up data)."""
    server(body=body((-600.2, "CONNECTED"), (980.1, "CONNECTED"), (990, "RUNNING"),
                     (1500, "RUNNING")))
    r = call("get_state_at", **PDF)
    assert r["state"] == "CONNECTED" and r["running"] is False
    assert r["time"]["cern_local"] == "2025-10-20 08:00:00 CEST"
    assert r["next_running"]["cern_local"] == "2025-10-20 08:16:30 CEST"


def test_running_without_publications_is_unknown(server, monkeypatch):
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: [])
    server(body=body((-600, "RUNNING"), (600, "RUNNING")))
    r = call("get_state_at", **PDF)
    assert r["running"] is None and "nothing was published" in r["conclusion"]


def test_idle_state_may_be_silent(server, monkeypatch):
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: [])
    server(body=body((-20000, "NONE"), (600, "NONE")))
    r = call("get_state_at", **PDF)
    assert r["running"] is False
    assert r["published_before"]["cern_local"] == "2025-10-20 02:26:40 CEST"
    assert r["published_after"]["cern_local"] == "2025-10-20 08:10:00 CEST"


def test_was_running(server, monkeypatch):
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: [MS0])
    server(body=body((-600, "RUNNING"), (600, "RUNNING")))
    r = call("get_state_at", **PDF)
    assert r["running"] is True and r["next_running"] is None


def test_no_archived_data_is_unknown_not_stopped(server):
    server(body=[])
    r = call("get_state_at", **PDF)
    assert r["available"] is False and r["running"] is None and r["state"] is None


def test_time_without_zone_is_refused_before_any_query(server):
    server(body=[])
    assert call("get_state_at", partition="ATLAS", time="2025-10-20T08:00")["reason"] == \
        "timezone_required"
    assert server.seen == []


@pytest.mark.parametrize("kw", [dict(status=500, text="x"), dict(status=404, text="x"),
                                dict(status=302, text=""), dict(text="not json")])
def test_failures_carry_no_state(server, kw):
    server(**kw)
    r = call("get_state_at", **PDF)
    assert r["available"] is False and "state" not in r and "running" not in r


def test_future_time(server):
    server(body=[])
    t = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    assert call("get_state_at", partition="ATLAS", time=t)["reason"] == "future_time"


def test_look_ahead_cannot_exceed_the_window_limit(server):
    server(body=[])
    assert call("get_state_at", **PDF, look_ahead_minutes=600)["reason"] == "window_too_large"
    assert server.seen == []


WIN = dict(partition="ATLAS", start="2025-10-20T08:00", end="2025-10-20T09:00", timezone="CERN")


def test_transitions(server):
    server(body=body((-5.5, "INITIAL"), (60, "CONFIGURED"), (120, "RUNNING")))
    r = call("get_state_transitions", **WIN)
    assert [(x["from_state"], x["to_state"]) for x in r["transitions"]] == \
        [("INITIAL", "CONFIGURED"), ("CONFIGURED", "RUNNING")]


def test_no_transitions_differs_from_no_data(server):
    server(body=body((0.5, "RUNNING"), (3000, "RUNNING")))
    r = call("get_state_transitions", **WIN)
    assert r["available"] is True and r["total"] == 0
    server(body=[])
    assert call("get_state_transitions", **WIN)["reason"] == "no_data"


def test_silent_running_time_is_unknown(server, monkeypatch):
    ups = [MS0 + s * 1000 for s in (*range(0, 1000, 20), *range(2000, 3600, 20))]
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: ups)
    server(body=body((0, "RUNNING"), (3600, "RUNNING")))
    assert call("get_state_durations", **WIN)["seconds_per_state"] == \
        {"RUNNING": 2580.0, "unknown": 1020.0}


def test_state_durations(server, monkeypatch):
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: [MS0 + s * 1000 for s in range(0, 3600, 20)])
    server(body=body((0, "RUNNING"), (3000, "RUNNING"), (3000.5, "CONNECTED"), (3600, "CONNECTED")))
    assert call("get_state_durations", **WIN)["seconds_per_state"] == \
        {"RUNNING": 3000.5, "CONNECTED": 599.5}


def test_durations_without_data(server):
    server(body=[])
    r = call("get_state_durations", **WIN)
    assert r["available"] is False and r["seconds_per_state"] == {"unknown": 3600.0}


def test_run_at(server):
    server(body=body((-10.5, 160902)))
    r = call("get_run_at", **PDF)
    n = r["run_number"]
    assert n["value"] == 160902 and n["series"] == "ATLAS.LumiBlock.RunNumber.RunParams.LumiBlock"
    assert n["published_before"]["cern_local"] == "2025-10-20 07:59:49 CEST"


def test_one_failing_value_does_not_hide_the_others(server, monkeypatch):
    real = pbeast.read_series
    def flaky(sid, *a, **k):
        if "LumiBlockNumber" in sid:
            raise PBeastError("not_found", "no such class")
        return real(sid, *a, **k)
    monkeypatch.setattr(pbeast, "read_series", flaky)
    server(body=body((-10.5, 7)))
    r = call("get_run_at", **PDF)
    assert r["available"] is True and r["run_type"]["available"] is True
    assert r["lumiblock"]["reason"] == "not_found"


def test_run_number_published_hours_ago_is_found(server):
    server(body=body((-1.5 * 3600, 160902)))
    r = call("get_run_at", **PDF)
    assert r["run_number"]["value"] == 160902


def test_search_for_earlier_values_respects_the_query_limit(server):
    server(body=body((-6 * 3600, 160902)))
    r = call("get_run_at", **PDF)
    assert r["run_number"]["available"] is False
    assert all(int(q.url.params["prevInterval"]) <= 7200 for q in server.seen)


def test_known_series():
    assert "rc_state" in call("list_known_series", name_contains="state")["series"]


SER = dict(is_class="RCStateInfo", attribute="state", object_name="RunCtrl.RootController")


def test_get_series(server):
    server(body=body((0.5, "A"), (10, "A"), (20, None)))
    r = call("get_series", **WIN, **SER)
    assert [s["value"] for s in r["segments"]] == ["A", None]


def test_long_series_is_cut_and_flagged(server):
    server(body=body(*((i + .5, i) for i in range(80))))
    r = call("get_series", **WIN, **SER)
    assert len(r["segments"]) == 50 and r["total_segments"] == 80 and r["truncated"] is True


def test_known_series_by_name(server):
    server(body=body((0.5, 11)))
    assert call("get_known_series", name="lumiblock", **WIN)["segments"][0]["value"] == 11


def test_known_run_control_series_uses_the_partitions_root_controller(server):
    server(body=body((0.5, "RUNNING")))
    r = call("get_known_series", name="rc_state", **{**WIN, "partition": "initial"})
    assert "RunCtrl.DefaultRootController" in r["series"]


def test_unknown_series_name_lists_the_valid_ones():
    r = call("get_known_series", name="nope", **WIN)
    assert r["reason"] == "unknown_series" and "rc_state" in r["detail"]


def test_counter_change(server):
    server(body=body((0.5, 100), (60, 250)))
    r = call("get_counter_change", counter="l1_triggers", **WIN)
    assert r["change"] == 150 and r["reset_seen"] is False


def test_counter_reset_gives_no_difference(server):
    server(body=body((0.5, 900), (60, 5), (120, 50)))
    r = call("get_counter_change", counter="l1_triggers", **WIN)
    assert r["change"] is None and r["reset_seen"] is True


def test_counter_without_data_is_not_zero(server):
    server(body=[])
    r = call("get_counter_change", counter="recorded_events", **WIN)
    assert r["reason"] == "no_data" and "change" not in r


def test_every_tool_has_parameters():
    """The gateway garbled calls to zero-argument tools in DAQ-1."""
    for t in tools():
        assert t.input_schema["properties"], t.name


def test_tool_names():
    assert {t.name for t in tools()} == {
        "pbeast_health", "list_partitions", "list_classes", "list_attributes", "list_objects",
        "get_state_at", "get_state_transitions", "get_state_durations", "get_run_at",
        "list_known_series", "get_series", "get_known_series", "get_counter_change", "get_rates_at",
        "get_rate_statistics", "get_stream_rates_at", "get_lhc_at", "get_controllers_at",
        "get_taking_data_at", "get_taking_data_periods", "get_problem_at", "get_problem_periods",
        "get_stable_beams_at", "get_stable_beams_periods", "get_rate_anomalies", "get_data_freshness",
        "get_incident_timeline",
        "summarize_period",
        "explain_tdaq_term",
        "get_ros_at"}


def test_simulator_matches_the_documented_scenario(monkeypatch):
    import sim_pbeast
    monkeypatch.setattr(pbeast, "read_series",
                        lambda sid, a, b, prev_seconds=60: sim_pbeast.read_series(sid, a, b))
    r = call("get_state_at", **{**PDF, "partition": "SIM_ATLAS"})
    assert r["running"] is False
    assert r["next_running"]["cern_local"] == "2025-10-20 08:16:30 CEST"
    assert call("get_state_at", partition="SIM_ATLAS", time="2025-10-20T08:55",
                timezone="CERN")["running"] is None       # unpublished: unknown


def test_conclusion_sentences(server):
    server(body=body((-600, "CONNECTED"), (980, "CONNECTED"), (990, "RUNNING")))
    r = call("get_state_at", **PDF)
    assert list(r)[0] == "conclusion"
    assert r["conclusion"] == ("ATLAS was not running at 2025-10-20 08:00:00 CEST (state "
                               "CONNECTED). It entered RUNNING at 2025-10-20 08:16:30 CEST.")
    server(body=[])
    assert call("get_state_at", **PDF)["conclusion"].startswith("It is unknown whether")


def test_rates_have_units(server):
    server(body=body((-3.5, 49939)))
    r = call("get_rates_at", **PDF)
    assert r["l1_rate"]["value"] == 49939 and r["l1_rate"]["unit"] == "Hz"
    assert r["dead_time"]["unit"].startswith("fraction")


def test_missing_rate_is_not_zero(server):
    server(body=[])
    r = call("get_rates_at", **PDF)
    assert r["available"] is False and r["l1_rate"]["value"] is None


def test_old_rate_is_not_reported_as_current(server):
    server(body=body((-400, 50000)))
    assert call("get_rates_at", **PDF)["l1_rate"]["available"] is False


def test_rate_statistics(server):
    server(body=body((0.5, 10), (1800, 30), (3590, 30)))
    r = call("get_rate_statistics", rate="l1_rate", **WIN)
    assert (r["min"], r["max"], r["unit"]) == (10, 30, "Hz") and r["unknown_seconds"] > 0


def test_rate_statistics_without_data(server):
    server(body=[])
    assert call("get_rate_statistics", rate="dead_time", **WIN)["reason"] == "no_data"


def test_unknown_rate(server):
    assert call("get_rate_statistics", rate="x", **WIN)["reason"] == "unknown_rate"


def stream(name, rate):
    s = body((-5.5, rate))[0]
    return {**s, "tags": {"object": srv.STREAMS + name}}


def test_streams_are_sorted_and_total_is_separate(server):
    server(body=[stream("Global", 15), stream("debug_x", 1), stream("physics_Main", 14)])
    r = call("get_stream_rates_at", **PDF)
    assert r["total"] == 15 and list(r["streams"]) == ["physics_Main", "debug_x"]


def test_no_streams(server):
    server(body=[])
    assert call("get_stream_rates_at", **PDF)["reason"] == "no_data"


def test_negative_look_ahead(server):
    server(body=[])
    assert call("get_state_at", **PDF, look_ahead_minutes=-10)["reason"] == "bad_window"


def by_series(monkeypatch, state, value):
    """Different replies for the state series and for everything else."""
    def read(sid, *a, **k):
        return body((-60.5, state if "RCStateInfo" in sid else value))
    monkeypatch.setattr(pbeast, "read_series", read)


def test_left_over_run_values_are_not_reported(monkeypatch):
    # Seen live: "in a Physics run" at 08:00 although the state was NONE
    by_series(monkeypatch, "NONE", "Physics")
    r = call("get_run_at", **PDF)
    assert r["run_active"] is False and r["reason"] == "no_active_run"
    assert "run_type" not in r and r["conclusion"].startswith("No run was active")


@pytest.mark.parametrize("state", ["RUNNING", "HLTSTOPPED"])
def test_run_values_during_a_run(monkeypatch, state):
    by_series(monkeypatch, state, 5)
    r = call("get_run_at", **PDF)
    assert r["run_active"] is True and r["run_number"]["value"] == 5


def test_unknown_state_is_said_with_the_run_values(monkeypatch):
    by_series(monkeypatch, None, 5)
    r = call("get_run_at", **PDF)
    assert r["run_active"] is None and "unknown whether a run" in r["conclusion"]


def test_query_never_extends_beyond_now(server, monkeypatch):
    now = datetime(2025, 10, 20, 6, 10, tzinfo=timezone.utc)
    monkeypatch.setattr(srv.timeutil, "now", lambda: now)
    server(body=[])
    call("get_state_at", **PDF)                       # 08:00 CEST, ten minutes ago
    assert int(server.seen[0].url.params["to"]) == int(now.timestamp())


def test_time_a_few_minutes_ahead_is_future(server, monkeypatch):
    monkeypatch.setattr(srv.timeutil, "now",
                        lambda: datetime(2025, 10, 20, 5, 55, tzinfo=timezone.utc))
    server(body=[])
    for tool in ("get_state_at", "get_run_at", "get_rates_at", "get_stream_rates_at"):
        assert call(tool, **PDF)["reason"] == "future_time"
    assert server.seen == []


def test_counter_ignores_values_that_ended_before_the_window(server):
    server(body=body((-50, 1), (-40, 1), (0.5, 100), (60, 150)))
    assert call("get_counter_change", counter="l1_triggers", **WIN)["change"] == 50


def test_rates_search_two_minutes_back(server):
    server(body=[])
    call("get_rates_at", **PDF)
    assert all(int(q.url.params["from"]) == MS0 // 1000 - 120 for q in server.seen)


def test_run_values_search_two_hours_further_back(monkeypatch):
    prev = {}
    def read(sid, a, b, prev_seconds=60):
        prev[sid.split(".")[2]] = prev_seconds
        return body((-60.5, "RUNNING"))
    monkeypatch.setattr(pbeast, "read_series", read)
    call("get_run_at", **PDF)
    assert prev["run_type"] == 7200 and prev["state"] == 60


def test_transitions_say_that_the_cause_is_unknown(server):
    server(body=body((-5.5, "RUNNING"), (60, "ROIBSTOPPED")))
    assert call("get_state_transitions", **WIN)["cause"].startswith("not recorded")


# --- service partitions, LHC and luminosity (checked on real P-BEAST, 2026-12-10) ----------

def test_initial_has_another_root_controller(server):
    server(body=body((0.5, "RUNNING")))
    r = call("get_state_at", partition="initial", time="2025-10-20T08:00", timezone="CERN")
    assert r["series"] == "initial.RCStateInfo.state.RunCtrl.DefaultRootController"
    assert "DefaultRootController" in str(server.seen[0].url)


def test_other_partitions_keep_root_controller(server):
    server(body=body((0.5, "RUNNING")))
    r = call("get_state_transitions", partition="OLC", start="2025-10-20T08:00",
             end="2025-10-20T09:00", timezone="CERN")
    assert r["series"] == "OLC.RCStateInfo.state.RunCtrl.RootController"


def test_lhc_values_come_from_their_own_partition(server):
    server(body=body((-600, "Fill <br>for physics<br>")))
    r = call("get_lhc_at", time="2025-10-20T08:00", timezone="CERN")
    assert r["beam_mode"]["series"] == "initial.DdcStringInfo.value.LHC.BeamMode"
    assert r["fill_number"]["series"].startswith("OLC.FillSummary.FillNumber")
    assert r["lhc_message"]["value"] == "Fill / for physics"


def test_lhc_value_set_an_hour_before_is_in_force(server):
    server(body=body((-3600, "INJECTION PHYSICS BEAM")))
    r = call("get_lhc_at", time="2025-10-20T08:00", timezone="CERN")
    assert r["beam_mode"]["available"] is True


def test_known_series_names_the_partition_used(server):
    server(body=body((0.5, "STABLE BEAMS")))
    r = call("get_known_series", name="beam_mode", partition="ATLAS", start="2025-10-20T08:00",
             end="2025-10-20T09:00", timezone="CERN")
    assert r["series"].startswith("initial.") and "initial" in r["note"]


def test_known_series_lists_lhc_names():
    r = call("list_known_series", name_contains="beam")
    assert r["series"]["beam_mode"]["partition"] == "initial"


def test_no_data_does_not_claim_the_archive_lacks_it(server):
    server(body=[])
    r = call("get_series", partition="OLC", is_class="C", attribute="a", object_name="o",
             start="2025-10-20T08:00", end="2025-10-20T09:00", timezone="CERN")
    assert "other names may hold" in r["detail"]


def ctrl(obj, *pts):
    return {"label": obj, "tags": {"object": obj},
            "datapoints": [[MS0 + int(s * 1000), v] for s, v in pts]}


def test_controllers_and_faults(monkeypatch):
    monkeypatch.setattr(pbeast, "objects", lambda *a: ["RunCtrl.A", "RunCtrl.B"])
    data = {"state": [ctrl("RunCtrl.A", (-30, "RUNNING")), ctrl("RunCtrl.B", (-30, "RUNNING"))],
            "fault": [ctrl("RunCtrl.A", (-30, 0)), ctrl("RunCtrl.B", (-30, 1))]}
    monkeypatch.setattr(pbeast, "read_series", lambda sid, *a, **k: data[sid.split(".")[2]])
    r = call("get_controllers_at", partition="OLC", time="2025-10-20T08:00", timezone="CERN")
    assert r["count_per_state"] == {"RUNNING": 2} and r["in_fault"] == ["B"]


def test_controllers_refuses_a_large_partition(monkeypatch):
    monkeypatch.setattr(pbeast, "objects", lambda *a: [f"RunCtrl.{i}" for i in range(101)])
    read = []
    monkeypatch.setattr(pbeast, "read_series", lambda *a, **k: read.append(a) or [])
    r = call("get_controllers_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")
    assert r["reason"] == "too_many_objects" and read == []


def ros_series(obj, *pts):
    return {"label": obj, "tags": {"object": obj},
            "datapoints": [[MS0 + int(s * 1000), v] for s, v in pts]}


def test_ros_rol_bandwidth_unpacks_nested_arrays_and_filters(server):
    # Real RobinNP shape: 12-element nested [[v], ...] array per ReadoutModule
    server(body=[
        ros_series("DF.ROS.ROS-FWD-AFP-00.ReadoutModule0",
                   (-5.5, [[2.5], [4.5], [0], [0], [0], [0], [0], [0], [0], [0], [0], [0]])),
        ros_series("DF.ROS.ROS-IBL-B-00.ReadoutModule0",
                   (-5.5, [[10.0], [15.0], [5.0], [0], [0], [0], [0], [0], [0], [0], [0], [0]])),
    ])
    r = call("get_ros_at", **PDF, metric="rol_input_bandwidth", top_n=1)
    bw = r["rol_input_bandwidth"]
    assert r["available"] is True and bw["available"] is True
    assert bw["module_count"] == 2 and bw["active_rol_count"] == 5
    assert bw["total_bandwidth_mb_s"] == 37.0 and bw["max_rol_mb_s"] == 15.0
    assert bw["top_modules"] == {"ROS-IBL-B-00.ReadoutModule0": 30.0}
    filtered = call("get_ros_at", **PDF, metric="rol_input_bandwidth", ros_filter="afp")
    assert filtered["ros_filter"] == "afp"
    assert filtered["rol_input_bandwidth"]["total_bandwidth_mb_s"] == 7.0


def test_ros_request_rate_summary(server):
    server(body=[
        ros_series("DF.ROS.ROS-FWD-AFP-00.TriggerIn0", (-5.5, 40.0)),
        ros_series("DF.ROS.ROS-IBL-B-00.TriggerIn0", (-5.5, 100.0)),
        ros_series("DF.ROS.ROS-IDLE-00.TriggerIn0", (-5.5, 0.0)),
    ])
    r = call("get_ros_at", **PDF, metric="ros_request_rate", top_n=2)
    req = r["ros_request_rate"]
    assert req["available"] is True and req["unit"] == "Hz"
    assert req["ros_count"] == 3 and req["zero_rate_count"] == 1
    assert req["total_rate_hz"] == 140.0 and req["min_hz"] == 0.0 and req["max_hz"] == 100.0
    assert list(req["top_ros"]) == ["ROS-IBL-B-00.TriggerIn0", "ROS-FWD-AFP-00.TriggerIn0"]


def test_ros_l1id_filters_unset_sentinel_and_surfaces_lagging_modules(server):
    u = 4294967295
    server(body=[
        ros_series("DF.ROS.ROS-FWD-AFP-00.ReadoutModule0",
                   (-5.5, [[84061417], [84061418], [u], [u]])),
        ros_series("DF.ROS.ROS-IBL-B-00.ReadoutModule0",
                   (-5.5, [[84064244], [84064248], [u], [u]])),
    ])
    r = call("get_ros_at", **PDF, metric="most_recent_l1id")
    l1 = r["most_recent_l1id"]
    assert l1["available"] is True and l1["unset_sentinel"] == u
    assert l1["active_rol_count"] == 4 and l1["inactive_rol_count"] == 4
    assert l1["min_l1id"] == 84061417 and l1["max_l1id"] == 84064248
    assert l1["spread"] == 84064248 - 84061417
    assert list(l1["lowest_l1id_modules"]) == [
        "ROS-FWD-AFP-00.ReadoutModule0", "ROS-IBL-B-00.ReadoutModule0"]


def test_ros_l1id_all_unset_is_not_reported_as_active(server):
    u = 4294967295
    server(body=[ros_series("DF.ROS.ROS-IDLE.ReadoutModule0", (-5.5, [[u], [u], [u]]))])
    r = call("get_ros_at", **PDF, metric="most_recent_l1id")
    assert r["available"] is False
    assert r["most_recent_l1id"]["reason"] == "no_active_channels"
    assert r["most_recent_l1id"]["inactive_rol_count"] == 3


def test_ros_error_cases(server):
    assert call("get_ros_at", **PDF, metric="nope")["reason"] == "unknown_metric"
    assert call("get_ros_at", **PDF, metric="ros_request_rate", top_n=0)["reason"] == "bad_limit"
    assert call("get_ros_at", **PDF, metric="ros_request_rate", top_n=99)["reason"] == "bad_limit"
    server(body=[])
    r = call("get_ros_at", **PDF, metric="all")
    assert r["available"] is False
    assert set(r) >= {"rol_input_bandwidth", "ros_request_rate", "most_recent_l1id"}
    assert all(r[m]["reason"] == "no_data"
               for m in ("rol_input_bandwidth", "ros_request_rate", "most_recent_l1id"))


def test_results_have_the_shared_provenance_fields(server):
    """tdaq_common.provenance: the same field names and types in DAQ-1 and DAQ-2."""
    from tdaq_common import provenance
    server(body=body((-600.2, "CONNECTED"), (980.1, "CONNECTED"), (990, "RUNNING")))
    p = provenance.check(call("get_state_at", **PDF))
    assert p.available and p.time.cern_local.endswith("CEST") and p.basis and p.series
    server(status=503, text="down")
    assert provenance.check(call("get_state_at", **PDF)).available is False


# -- taking data: RUNNING and L1 rate above 0 (supervisor's rule, 2026-12-11) ------------------

T0 = datetime(2025, 10, 20, 6, tzinfo=timezone.utc)          # 08:00 CEST


def fake_series(monkeypatch, state, rate):
    """state/rate: [(seconds after 08:00 CEST, value)]; every series is published often."""
    import series
    def seg(pts):
        return series.segments([series.Point(T0 + timedelta(seconds=s), v) for s, v in pts])
    def load(partition, cls, attr, obj, a, b, prev=60):
        pts = state if cls == "RCStateInfo" else rate
        return seg(pts), {"series": f"{partition}.{cls}.{attr}.{obj}", "source": "fake"}
    monkeypatch.setattr(srv, "_load", load)
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: [1])


def test_taking_data_when_running_with_triggers(monkeypatch):
    fake_series(monkeypatch, [(-600, "RUNNING"), (600, "RUNNING")], [(-30, 92000.0), (30, 91000.0)])
    r = call("get_taking_data_at", **PDF)
    assert r["taking_data"] is True and r["run_in_progress"] is True
    assert r["l1_rate"]["value"] == 92000.0 and "was taking data" in r["conclusion"]


def test_running_without_triggers_is_not_taking_data(monkeypatch):
    fake_series(monkeypatch, [(-600, "RUNNING"), (600, "RUNNING")], [(-30, 0), (30, 0)])
    r = call("get_taking_data_at", **PDF)
    assert r["taking_data"] is False and r["state"] == "RUNNING"
    assert "not taking data" in r["conclusion"] and "0 Hz" in r["basis"]


def test_no_run_is_not_taking_data(monkeypatch):
    fake_series(monkeypatch, [(-600, "CONNECTED"), (600, "CONNECTED")], [])
    r = call("get_taking_data_at", **PDF)
    assert r["taking_data"] is False and r["l1_rate"] is None


def test_unknown_rate_while_running_is_unknown(monkeypatch):
    fake_series(monkeypatch, [(-600, "RUNNING"), (600, "RUNNING")], [])
    r = call("get_taking_data_at", **PDF)
    assert r["taking_data"] is None and r["available"] is False and "unknown" in r["conclusion"]


def test_taking_data_periods_find_running_without_triggers(monkeypatch):
    """Like 2 June 2025: still RUNNING, but the L1 rate drops to 0 at 08:10."""
    rate = [(s, 90000.0) for s in range(-120, 600, 30)] + [(s, 0) for s in range(600, 3600, 30)]
    fake_series(monkeypatch, [(-900, "RUNNING"), (3600, "RUNNING")], rate)
    r = call("get_taking_data_periods", start="2025-10-20T08:00", end="2025-10-20T09:00",
             timezone="CERN")
    p = r["periods"]
    assert [x["taking_data"] for x in p] == [True, False]
    assert p[1]["from"]["cern_local"] == "2025-10-20 08:10:00 CEST"
    assert r["seconds"] == {"taking_data": 600.0, "not_taking_data": 3000.0, "unknown": 0}


def test_running_note_points_to_taking_data(server, monkeypatch):
    monkeypatch.setattr(pbeast, "read_updates", lambda *a: [1])
    server(body=body((-600.2, "RUNNING"), (980.1, "RUNNING")))
    r = call("get_state_at", **PDF)
    assert r["running"] is True and "get_taking_data_at" in r["note"]


# -- problem present: the top controller's fault flag, with reasons ---------------------------

def fake_attrs(monkeypatch, **by_attr):
    """by_attr: attribute -> [(seconds after 08:00 CEST, value)]."""
    import series
    def load(partition, cls, attr, obj, a, b, prev=60):
        pts = by_attr.get(attr, [])
        return (series.segments([series.Point(T0 + timedelta(seconds=s), v) for s, v in pts]),
                {"series": f"{partition}.{cls}.{attr}.{obj}", "source": "fake"})
    monkeypatch.setattr(srv, "_load", load)


ERR = [["Calorimeters: app in error (APPLICATION_ERROR)"]]


def test_problem_with_reasons_and_children(monkeypatch):
    fake_attrs(monkeypatch, fault=[(-60, 1), (60, 1)], errorReasons=[(-60, ERR), (60, ERR)],
               badChildren=[(-60, [["Calorimeters"]]), (60, [["Calorimeters"]])])
    r = call("get_problem_at", **PDF)
    assert r["problem"] is True and r["bad_children"] == ["Calorimeters"]
    assert r["error_reasons"] == [{"child": "Calorimeters", "text": "app in error",
                                   "code": "APPLICATION_ERROR"}]
    assert r["conclusion"].startswith("Yes") and "Calorimeters" in r["conclusion"]


def test_no_fault_is_no_problem_whatever_the_state(monkeypatch):
    fake_attrs(monkeypatch, fault=[(-60, 0), (60, 0)], errorReasons=[(-60, []), (60, [])],
               badChildren=[(-60, []), (60, [])])
    r = call("get_problem_at", **PDF)
    assert r["problem"] is False and r["conclusion"].startswith("No")


def test_unknown_fault_is_unknown(monkeypatch):
    fake_attrs(monkeypatch, fault=[(-3000, 0)])          # last value 50 min old, not held
    r = call("get_problem_at", **PDF)
    assert r["problem"] is None and r["available"] is False


def test_problem_periods(monkeypatch):
    fake_attrs(monkeypatch, fault=[(-60, 0), (600, 1), (1500, 1), (1530, 0), (3600, 0)],
               errorReasons=[(-60, []), (600, ERR), (1500, ERR), (1530, []), (3600, [])],
               badChildren=[(-60, []), (600, [["Calorimeters"]]), (1500, [["Calorimeters"]]),
                            (1530, []), (3600, [])])
    r = call("get_problem_periods", start="2025-10-20T08:00", end="2025-10-20T09:00",
             timezone="CERN")
    p = r["periods"]
    assert [x["problem"] for x in p] == [False, True, False]
    assert p[1]["from"]["cern_local"] == "2025-10-20 08:10:00 CEST" and p[1]["seconds"] == 930.0
    assert p[1]["bad_children"] == ["Calorimeters"]


# -- stable beams: the LHC beam mode, the flag only as fallback -------------------------------

def test_stale_flag_does_not_override_the_beam_mode(monkeypatch):
    """Like 20 Oct 2025 09:02: mode INJECTION PHYSICS BEAM, flag still 1 since 17 September."""
    month = 33 * 86400
    fake_attrs(monkeypatch, value=[])
    import series
    def load(partition, cls, attr, obj, a, b, prev=60):
        pts = ([(-1700, "INJECTION PHYSICS BEAM")] if obj == "LHC.BeamMode"
               else [(-month, 1), (2700, 1)])
        return (series.segments([series.Point(T0 + timedelta(seconds=s), v) for s, v in pts]),
                {"series": obj, "source": "fake"})
    monkeypatch.setattr(srv, "_load", load)
    r = call("get_stable_beams_at", time="2025-10-20T08:00", timezone="CERN")
    assert r["stable_beams"] is False and "INJECTION PHYSICS BEAM" in r["basis"]
    assert any("disagrees" in w for w in r["warnings"]) and any("stale" in w for w in r["warnings"])


def test_stable_beams_from_the_beam_mode(monkeypatch):
    import series
    def load(partition, cls, attr, obj, a, b, prev=60):
        pts = [(-60, "STABLE BEAMS"), (60, "STABLE BEAMS")] if obj == "LHC.BeamMode" else [(-60, 1)]
        return (series.segments([series.Point(T0 + timedelta(seconds=s), v) for s, v in pts]),
                {"series": obj, "source": "fake"})
    monkeypatch.setattr(srv, "_load", load)
    r = call("get_stable_beams_at", time="2025-10-20T08:00", timezone="CERN")
    assert r["stable_beams"] is True and r["warnings"] is None


def test_flag_is_the_fallback_when_the_mode_is_unknown(monkeypatch):
    import series
    def load(partition, cls, attr, obj, a, b, prev=60):
        pts = [] if obj == "LHC.BeamMode" else [(-60, 0), (60, 0)]
        return (series.segments([series.Point(T0 + timedelta(seconds=s), v) for s, v in pts]),
                {"series": obj, "source": "fake"})
    monkeypatch.setattr(srv, "_load", load)
    r = call("get_stable_beams_at", time="2025-10-20T08:00", timezone="CERN")
    assert r["stable_beams"] is False and "flag" in r["basis"]


def test_stable_beams_periods(monkeypatch):
    import series
    def load(partition, cls, attr, obj, a, b, prev=60):
        pts = ([(-600, "ADJUST"), (1500, "STABLE BEAMS"), (3600, "STABLE BEAMS")]
               if obj == "LHC.BeamMode" else [])
        return (series.segments([series.Point(T0 + timedelta(seconds=s), v) for s, v in pts]),
                {"series": obj, "source": "fake"})
    monkeypatch.setattr(srv, "_load", load)
    r = call("get_stable_beams_periods", start="2025-10-20T08:00", end="2025-10-20T09:00",
             timezone="CERN")
    assert [p["stable_beams"] for p in r["periods"]] == [False, True]
    assert r["periods"][1]["from"]["cern_local"] == "2025-10-20 08:25:00 CEST"


# -- rate anomalies (upgrade plan A3) -------------------------------------------------------

def anomalies(monkeypatch, state, rate):
    fake_series(monkeypatch, state, rate)
    return call("get_rate_anomalies", start="2025-10-20T08:00", end="2025-10-20T09:00",
                timezone="CERN")


def test_short_dip_is_found_with_its_times_and_threshold(monkeypatch):
    """Like 17 Sep 2025: 92 kHz, about 30 Hz for 25 s, then 92 kHz again."""
    rate = [(s, 92000.0) for s in range(-120, 3600, 5)]
    rate = [(s, 33.0 if 600 <= s < 625 else v) for s, v in rate]
    r = anomalies(monkeypatch, [(-900, "RUNNING"), (3600, "RUNNING")], rate)
    (d,) = r["anomalies"]
    assert d["kind"] == "dip" and d["seconds"] == 25 and d["lowest_hz"] == 33.0
    assert d["from"]["cern_local"] == "2025-10-20 08:10:00 CEST"
    assert r["dip_threshold_hz"] == 9200 and "10%" in r["rule"] and "1 dip" in r["conclusion"]


def test_zero_rate_while_running_to_the_end(monkeypatch):
    rate = [(s, 90000.0) for s in range(-120, 600, 30)] + [(s, 0) for s in range(600, 3600, 30)]
    r = anomalies(monkeypatch, [(-900, "RUNNING"), (3600, "RUNNING")], rate)
    (z,) = r["anomalies"]
    assert z["kind"] == "zero_while_running" and z["seconds"] == 3000
    assert "end of the asked window" in z["note"]


def test_no_anomaly_and_no_run(monkeypatch):
    rate = [(s, 50000.0) for s in range(-120, 3600, 30)]
    r = anomalies(monkeypatch, [(-900, "RUNNING"), (3600, "RUNNING")], rate)
    assert r["anomalies"] == [] and r["conclusion"].startswith("No rate anomaly")
    r = anomalies(monkeypatch, [(-900, "NONE"), (3600, "NONE")], [(s, 0) for s in range(0, 3600, 30)])
    assert r["anomalies"] == [] and "no run in progress" in r["conclusion"]


def test_zero_rate_outside_a_run_is_not_an_anomaly(monkeypatch):
    state = [(-900, "RUNNING"), (1795, "RUNNING"), (1800, "STOPPED"), (3600, "STOPPED")]
    rate = [(s, 70000.0) for s in range(-120, 1800, 30)] + [(s, 0) for s in range(1800, 3600, 30)]
    r = anomalies(monkeypatch, state, rate)
    assert r["anomalies"] == []


# -- data freshness (upgrade plan A9) -------------------------------------------------------

def test_freshness_finds_the_newest_archived_time(monkeypatch):
    import timeutil
    now = timeutil.parse("2026-12-12T12:00", "UTC")
    newest = timeutil.parse("2026-12-10T09:45:28", "UTC")
    calls = []

    def updates(sid, a, b):
        calls.append((a, b))
        assert b - a <= 3600                       # small requests only
        return [ms for ms in range(a * 1000, min(b, int(newest.timestamp()) + 1) * 1000, 1000)]
    monkeypatch.setattr(pbeast, "read_updates", updates)
    monkeypatch.setattr(timeutil, "now", lambda: now)
    srv._fresh.clear()
    r = call("get_data_freshness", refresh=True)
    assert r["newest"]["utc"] == "2026-12-10 09:45:28 UTC" and r["behind_hours"] == 50.2
    assert len(calls) <= 15 and "not in the archive yet" in r["conclusion"]
    n = len(calls)
    call("get_data_freshness")                     # cached
    assert len(calls) == n


def test_freshness_when_up_to_date(monkeypatch):
    import timeutil
    now = timeutil.parse("2026-12-12T12:00", "UTC")
    monkeypatch.setattr(pbeast, "read_updates", lambda sid, a, b: [(b - 2) * 1000])
    monkeypatch.setattr(timeutil, "now", lambda: now)
    r = call("get_data_freshness", refresh=True)
    assert r["behind_hours"] == 0.0


def test_no_data_after_the_archive_end_says_not_archived_yet(monkeypatch):
    import timeutil
    now = timeutil.parse("2026-12-12T12:00", "UTC")
    monkeypatch.setattr(timeutil, "now", lambda: now)
    srv._fresh.clear()
    srv._fresh.update(checked=now, newest=timeutil.parse("2026-12-10T09:45:28", "UTC"),
                      reply={"newest": timeutil.describe(timeutil.parse("2026-12-10T09:45:28", "UTC"))})
    monkeypatch.setattr(pbeast, "read_series", lambda *a, **k: [])
    r = call("get_state_at", partition="ATLAS", time="2026-12-11T10:00", timezone="CERN")
    assert r["reason"] == "not_archived_yet" and "2026-12-10 10:45:28 CET" in r["conclusion"]
    r = call("get_state_at", partition="ATLAS", time="2026-12-12T13:30", timezone="CERN")
    assert r["reason"] == "future_time"
    r = call("get_state_at", partition="ATLAS", time="2026-12-09T10:00", timezone="CERN")
    assert r.get("reason") != "not_archived_yet"          # before the newest data: no note
    srv._fresh.clear()


# -- incident timeline (upgrade plan A1) ----------------------------------------------------

def test_timeline_reports_a_missing_source_instead_of_failing(monkeypatch):
    """Like E10, recorded without fault, errors or LHC values."""
    import series
    def load(partition, cls, attr, obj, a, b, prev=60):
        if attr != "state":
            raise srv.PBeastError("not_recorded", f"{attr} was not recorded")
        pts = [series.Point(T0 + timedelta(seconds=s), v)
               for s, v in [(-600, "CONNECTED"), (300, "RUNNING"), (3000, "RUNNING")]]
        return series.segments(pts), {"series": "x", "source": "fake"}
    monkeypatch.setattr(srv, "_load", load)
    r = call("get_incident_timeline", start="2025-10-20T08:00", end="2025-10-20T09:00",
             timezone="CERN")
    assert r["available"] and r["counts"] == {"state": 1}
    assert {u["source"] for u in r["unavailable"]} == {"fault flag", "error reasons",
                                                     "LHC beam mode", "stop reason", "run number",
                                                     "L1 rate"}


def test_state_durations_never_negative_across_stale_gap(monkeypatch):
    """ISS-010: silent-gap subtraction must respect MAX_STALENESS cap and never go negative."""
    monkeypatch.setattr(pbeast, "read_series", lambda *a, **k: body((0, "RUNNING"), (100, "RUNNING"),
                                                                    (2000, "CONNECTED"), (3600, "CONNECTED")))
    monkeypatch.setattr(pbeast, "read_updates", lambda *a, **k: [])
    r = call("get_state_durations", **WIN)
    assert r["seconds_per_state"]["RUNNING"] >= 0.0
    assert sum(r["seconds_per_state"].values()) == pytest.approx(3600.0)


def test_add_lag_does_not_clobber_operational_errors(monkeypatch):
    """ISS-011: auth/timeout/unreachable/server_error must never become not_archived_yet."""
    import timeutil
    now = timeutil.parse("2026-12-12T12:00", "UTC")
    monkeypatch.setattr(timeutil, "now", lambda: now)
    fresh_called = []
    monkeypatch.setattr(srv, "_freshness", lambda *a, **k: fresh_called.append(1))
    for err_code in ("auth_required", "timeout", "unreachable", "server_error", "unknown_metric"):
        monkeypatch.setattr(pbeast, "read_series",
                            lambda *a, c=err_code, **k: (_ for _ in ()).throw(srv.PBeastError(c, "boom")))
        r = call("get_state_at", partition="ATLAS", time="2026-12-11T10:00", timezone="CERN")
        assert r["reason"] == err_code
    assert fresh_called == []


def test_newest_survives_empty_60d_boundary_and_mid_outage(monkeypatch):
    """ISS-017: empty now-60d or an older outage must not abort or skew freshness search."""
    import timeutil
    now = timeutil.parse("2026-12-12T12:00", "UTC")
    newest = timeutil.parse("2026-12-11T10:30:00", "UTC")
    gap_end = timeutil.parse("2026-12-01T00:00:00", "UTC")
    def updates(sid, a, b):
        # Data exists only between Dec 1 and Dec 11 10:30 (nothing at now-60d!)
        lo = max(a, int(gap_end.timestamp()))
        hi = min(b, int(newest.timestamp()) + 1)
        return [lo * 1000, (hi - 1) * 1000] if hi > lo else []
    monkeypatch.setattr(pbeast, "read_updates", updates)
    monkeypatch.setattr(timeutil, "now", lambda: now)
    srv._fresh.clear()
    r = call("get_data_freshness", refresh=True)
    assert r["available"] is True and r["newest"]["utc"] == "2026-12-11 10:30:00 UTC"
