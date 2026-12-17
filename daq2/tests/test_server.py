import json
import asyncio
from datetime import datetime, timedelta, timezone

from fastmcp import Client

import pbeast
import server


def call(name: str, **kwargs):
    return getattr(server, name)(**kwargs)


def test_no_meaning_layer_or_default_atlas_tools():
    async def inspect_tools():
        async with Client(server.mcp) as c:
            return await c.list_tools()

    tools = asyncio.run(inspect_tools())
    names = {t.name for t in tools}
    for removed in ("get_taking_data_at", "get_problem_at", "get_stable_beams_at",
                    "get_rate_anomalies", "get_incident_timeline", "summarize_period",
                    "explain_tdaq_term", "get_ros_at"):
        assert removed not in names

    # Verify partition-scoped tools have NO default value for `partition`
    for t in tools:
        props = (t.input_schema or {}).get("properties", {})
        if "partition" in props:
            assert "default" not in props["partition"], f"{t.name} must not default partition"


def test_get_state_at_matches_partition_case_insensitively_and_rejects_bad(monkeypatch):
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS", "initial"])
    t_ms = int(datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc).timestamp() * 1000)
    monkeypatch.setattr(
        pbeast,
        "read_series",
        lambda sid, a, b, prev_seconds=60, regexp=False: [
            {"target": sid, "datapoints": [[t_ms - 10_000, "NONE"], [t_ms + 10_000, "NONE"]]}
        ],
    )

    r = call("get_state_at", partition="atlas", time="2025-10-20T08:00", timezone="CERN")
    assert r["available"] is True and r["partition"] == "ATLAS" and r["state"] == "NONE"

    bad = call("get_state_at", partition="5", time="2025-10-20T08:00", timezone="CERN")
    assert bad["available"] is False and bad["reason"] == "invalid_partition"
    assert bad["available_partitions"] == ["ATLAS", "initial"]


def test_get_series_rejects_empty_and_placeholder_args_and_validates_class(monkeypatch):
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(pbeast, "classes", lambda p: ["RCStateInfo", "HLTSV"])

    r1 = call("get_series", partition="", is_class="", attribute="", object_name="",
              start="2025-10-20T08:00", end="2025-10-20T09:00", timezone="CERN")
    assert r1["available"] is False and r1["reason"] == "partition_required"

    r2 = call("get_series", partition="atlas", is_class="BadClass", attribute="state",
              object_name="RunCtrl.RootController", start="2025-10-20T08:00",
              end="2025-10-20T09:00", timezone="CERN")
    assert r2["available"] is False and r2["reason"] == "invalid_class"

    r3 = call("get_series", partition="atlas", is_class="rcstateinfo", attribute="dummy",
              object_name="RunCtrl.RootController", start="2025-10-20T08:00",
              end="2025-10-20T09:00", timezone="CERN")
    assert r3["available"] is False and r3["reason"] == "invalid_attribute"


def test_get_state_transitions_supports_interval_and_last_n(monkeypatch):
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    base = datetime(2025, 7, 11, 20, 30, tzinfo=timezone.utc)
    states = ["RUNNING", "ROIBSTOPPED", "HLTSTOPPED", "SFOSTOPPED", "GTHSTOPPED", "CONNECTED"]
    dps = [
        [int((base + timedelta(minutes=i * 5)).timestamp() * 1000), st]
        for i, st in enumerate(states)
    ]

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        in_win = [p for p in dps if (a - prev_seconds) * 1000 <= p[0] <= b * 1000]
        return [{"target": sid, "datapoints": in_win}] if in_win else []

    monkeypatch.setattr(pbeast, "read_series", fake_read)

    # 1) Interval mode: all 5 transitions
    r_all = call("get_state_transitions", partition="atlas",
                 start="2025-07-11T22:30", end="2025-07-11T23:30", timezone="CERN")
    assert r_all["available"] is True and r_all["mode"] == "interval"
    assert r_all["partition"] == "ATLAS" and r_all["total"] == 5 and len(r_all["transitions"]) == 5

    # 2) Interval + last_n mode: last 2 transitions inside the interval
    r_slice = call("get_state_transitions", partition="atlas",
                   start="2025-07-11T22:30", end="2025-07-11T23:30", timezone="CERN", last_n=2)
    assert r_slice["available"] is True and r_slice["mode"] == "interval_last_n"
    assert r_slice["returned"] == 2
    assert [t["to_state"] for t in r_slice["transitions"]] == ["GTHSTOPPED", "CONNECTED"]

    # 3) Backward last_n mode (no start, only end + last_n=3)
    r_back = call("get_state_transitions", partition="atlas",
                  end="2025-07-11T23:30", timezone="CERN", last_n=3)
    assert r_back["available"] is True and r_back["mode"] == "last_n"
    assert r_back["returned"] == 3
    assert [t["to_state"] for t in r_back["transitions"]] == ["SFOSTOPPED", "GTHSTOPPED", "CONNECTED"]


def test_get_rc_commands_merges_transitions_and_commands(monkeypatch):
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    base = datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc)

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        if "lastTransitionName" in sid:
            dps = [
                [int((base + timedelta(minutes=1)).timestamp() * 1000), "INITIALIZE"],
                [int((base + timedelta(minutes=5)).timestamp() * 1000), "CONFIGURE"],
                [int((base + timedelta(minutes=10)).timestamp() * 1000), "START"],
            ]
        else:
            dps = [
                [int((base + timedelta(minutes=2)).timestamp() * 1000), ""],
                [int((base + timedelta(minutes=7)).timestamp() * 1000), "DISABLE"],
            ]
        in_win = [p for p in dps if (a - prev_seconds) * 1000 <= p[0] <= b * 1000]
        return [{"target": sid, "datapoints": in_win}] if in_win else []

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    r = call("get_rc_commands", partition="atlas",
             start="2025-10-20T08:00", end="2025-10-20T08:30", timezone="CERN", last_n=3)
    assert r["available"] is True and r["partition"] == "ATLAS"
    assert [c["name"] for c in r["commands"]] == ["CONFIGURE", "DISABLE", "START"]
    assert "does not record who sent" in r["sender_note"]


def test_queries_made_in_worker_threads_reach_the_verbose_log():
    """`-v` must print every P-BEAST query, also those made by `_parallel_map` worker threads."""
    from tdaq_common import servers as cs

    cs._reset_queries()
    server._parallel_map(["a", "b", "c"], lambda k: cs.record_query("pbeast", f"q-{k}"))
    got = sorted(q["url"] for q in cs._pop_queries())
    assert got == ["q-a", "q-b", "q-c"]


def test_get_state_at_summary_says_when_running_started(monkeypatch):
    """Instructions example: not running at 08:00, entered RUNNING at 08:16:28 CERN time."""
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    t_ms = int(datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc).timestamp() * 1000)
    run_ms = int(datetime(2025, 10, 20, 6, 16, 28, tzinfo=timezone.utc).timestamp() * 1000)
    ready = {"ready4physics": [[run_ms + 60_000, 1]]}

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        attr = sid.split(".")[2]
        if attr in ready:
            return [{"target": sid, "datapoints": ready[attr]}] if ready[attr] else []
        return [{"target": sid, "datapoints": [[t_ms - 10_000, "NONE"], [t_ms + 10_000, "NONE"],
                                               [run_ms, "RUNNING"]]}]

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    r = call("get_state_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")
    assert r["summary"] == ("ATLAS was not running at 2025-10-20 08:00:00 CEST (state NONE); "
                            "it entered RUNNING at 2025-10-20 08:16:28 CEST.")
    assert "mode" not in r and "get_controllers_at" in r["fault_note"]
    # Incident check: asked how long a fault lasted, a model searched for a class "RunCtrl.RootController".
    assert "name='rc_fault'" in r["fault_note"] and "is_class='RCStateInfo'" in r["fault_note"]
    # Incident check: gpt-oss-20b could not tell whether ATLAS was in Physics mode while RUNNING.
    r = call("get_state_at", partition="ATLAS", time="2025-10-20T08:20", timezone="CERN")
    assert r["summary"] == "ATLAS was RUNNING in Physics mode at 2025-10-20 08:20:00 CEST."
    ready["ready4physics"] = [[run_ms + 60_000, 0]]
    r = call("get_state_at", partition="ATLAS", time="2025-10-20T08:20", timezone="CERN")
    assert r["mode"] == "StandBy" and r["ready4physics"] == 0
    ready["ready4physics"] = []
    r = call("get_state_at", partition="ATLAS", time="2025-10-20T08:20", timezone="CERN")
    assert r["mode"] is None and r["summary"].endswith("(Physics/StandBy mode unknown).")


def test_controllers_at_refuses_a_regex_query_over_a_big_partition(monkeypatch):
    """No regexps over big partitions: count the controllers first, ask for one if too many."""
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(pbeast, "objects", lambda *a: [f"RunCtrl.App{i}" for i in range(101)])
    t_ms = int(datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc).timestamp() * 1000)
    calls = []

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        calls.append((sid, regexp))
        value = {"state": "RUNNING", "fault": True}.get(sid.split(".")[2])
        return [{"target": sid, "datapoints": [[t_ms - 5_000, value]]}] if value is not None else []

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    r = call("get_controllers_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")
    assert r["available"] is False and r["reason"] == "too_many_objects"
    assert calls == []
    # Live check: the model offered "HLT" and "DF" as examples and blamed the archive. The reply
    # now says the limit is the assistant's own and gives real names to choose from.
    assert r["total_controllers"] == 101 and "not the archive's" in r["detail"]
    assert r["controller_names"][0] == "App0" and len(r["controller_names"]) == server.MAX_SHOWN_NAMES
    assert r["names_truncated"] is True and r["total_is_minimum"] is False

    # Live check: ATLAS returned exactly 5000 names, P-BEAST's list cap, so the count is a minimum.
    monkeypatch.setattr(pbeast, "objects",
                        lambda *a: [f"RunCtrl.App{i}" for i in range(pbeast.MAX_NAMES)])
    r = call("get_controllers_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")
    assert r["total_is_minimum"] is True and f"at least {pbeast.MAX_NAMES}" in r["detail"]

    r = call("get_controllers_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN",
             controller="RunCtrl.HLT")
    assert r["available"] is True and r["total_controllers"] == 1
    assert "name='rc_fault'" in r["history_note"]
    assert r["controllers"][0] == {"controller": "HLT", "state": "RUNNING", "fault": True,
                                   "busy": None, "transition_time": None,
                                   "last_transition": None, "current_transition": None}
    assert calls and not any(regexp for _, regexp in calls)
    assert all(sid.endswith(".RunCtrl.HLT") for sid, _ in calls)


def test_last_n_search_reach_is_bounded():
    # Data reads stay at most 6 chunks; only the single newest-point lookup reaches a year back.
    assert server.LAST_N_MAX_CHUNKS <= 6 and server.LAST_N_LOOKBACK_DAYS <= 366
    assert server.RUN_PREV <= 31 * 86400


def test_newest_point_lookup_reaches_months_back_in_one_call(monkeypatch):
    """Live: the newest ATLAS state on the testbed was 5 months old; 30 days found nothing."""
    old = datetime(2026, 7, 3, 9, 47, 30, tzinfo=timezone.utc)
    calls = []

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        calls.append(prev_seconds)
        return [{"label": "RunCtrl.RootController", "datapoints": [[int(old.timestamp() * 1000), "NONE"]]}]

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    got = server._newest_point_before("ATLAS.RCStateInfo.state.RunCtrl.RootController",
                                      datetime(2026, 12, 17, tzinfo=timezone.utc))
    assert got == old and len(calls) == 1 and calls[0] >= 150 * 86400


def test_get_series_reads_a_named_series_or_an_explicit_one(monkeypatch):
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS", "initial"])
    monkeypatch.setattr(pbeast, "classes", lambda p: ["RCStateInfo"])
    t_ms = int(datetime(2025, 10, 20, 6, 10, tzinfo=timezone.utc).timestamp() * 1000)
    seen = []

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        seen.append(sid)
        return [{"target": sid, "datapoints": [[t_ms, 1]]}]

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    kw = dict(start="2025-10-20T08:00", end="2025-10-20T08:30", timezone="CERN")
    r = server.get_series(partition="atlas", name="stable_beams", **kw)
    assert r["available"] is True and seen[-1] == "initial.DdcIntInfo.value.LHC.StableBeamsFlag"
    r = server.get_series(partition="atlas", name="rc_state", **kw)
    assert seen[-1] == "ATLAS.RCStateInfo.state.RunCtrl.RootController"
    r = server.get_series(partition="atlas", is_class="rcstateinfo", attribute="fault",
             object_name="RunCtrl.RootController", **kw)
    assert seen[-1] == "ATLAS.RCStateInfo.fault.RunCtrl.RootController"
    r = server.get_series(partition="atlas", name="nonsense", **kw)
    assert r["available"] is False and r["reason"] == "unknown_series"


def test_lhc_flag_set_hours_before_is_still_found(monkeypatch):
    """Incident check: stable beams were set at 00:21:42 CEST and a run stopped at 04:19. Reading
    back only 2 h, get_lhc_at said the flag was unknown."""
    set_at = datetime(2026, 5, 2, 22, 21, 42, tzinfo=timezone.utc)   # 00:21:42 CEST
    points = {"StableBeamsFlag": [int(set_at.timestamp() * 1000), 1],
              "BeamEnergy": [int(set_at.timestamp() * 1000), 6798.7]}

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        p = points[sid.rsplit(".", 1)[-1]]
        return [{"target": sid, "datapoints": [p]}] if (a - prev_seconds) * 1000 <= p[0] <= b * 1000 else []

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    r = call("get_lhc_at", time="2026-05-03T04:19", timezone="CERN")
    assert r["stable_beams"]["available"] is True and r["stable_beams"]["value"] == 1
    assert r["stable_beams"]["published_before"]["cern_local"] == "2026-05-03 00:21:42 CEST"

def _real_reply(part, cls, attr, obj, points):
    """One series exactly as live P-BEAST returns it (label + tags, no `target`)."""
    return {"label": obj, "isString": isinstance(points[0][1], str),
            "tags": {"partition": part, "class": cls, "attribute": attr, "object": obj},
            "datapoints": points}


def test_get_controllers_at_reads_names_from_a_real_pbeast_reply(monkeypatch):
    """Live: every call crashed with KeyError 'target'; P-BEAST names series in label/tags."""
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    t_ms = int(datetime(2026, 5, 26, 10, 40, tzinfo=timezone.utc).timestamp() * 1000)
    values = {"state": ("RUNNING", "RUNNING"), "fault": (True, False), "busy": (False, False),
              "transitionTime": (1200.0, 300.0), "lastTransitionName": ("START", "START"),
              "currentTransitionName": ("", "")}

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        assert regexp is True
        attr = sid.split(".")[2]
        root, hlt = values[attr]
        return [_real_reply("ATLAS", "RCStateInfo", attr, "RunCtrl.RootController", [[t_ms - 5000, root]]),
                _real_reply("ATLAS", "RCStateInfo", attr, "RunCtrl.HLT", [[t_ms - 5000, hlt]])]

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    monkeypatch.setattr(pbeast, "objects", lambda *a, **k: ["RunCtrl.RootController", "RunCtrl.HLT"])
    r = call("get_controllers_at", partition="ATLAS", time="2026-05-26T12:40", timezone="CERN")
    assert r["available"] is True and r["total_controllers"] == 2
    root = next(c for c in r["controllers"] if c["controller"] == "RootController")
    assert root["fault"] is True and root["state"] == "RUNNING"
    assert r["faulted_count"] == 1


def test_get_stream_rates_at_reads_names_from_a_real_pbeast_reply(monkeypatch):
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    t_ms = int(datetime(2026, 5, 26, 10, 40, tzinfo=timezone.utc).timestamp() * 1000)
    obj = "DF.TopMIG-IS:HLT.Counters.physics_Main"

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        attr = sid.split(".")[2]
        return [_real_reply("ATLAS", "SFOngCounters", attr, obj, [[t_ms - 5000, 1000.0]])]

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    r = call("get_stream_rates_at", partition="ATLAS", time="2026-05-26T12:40", timezone="CERN")
    assert "physics_Main" in json.dumps(r)
