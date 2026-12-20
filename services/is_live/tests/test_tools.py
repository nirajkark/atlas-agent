"""Tests for `tdaq_is_live` tools, MCP server profiles, and WP2 protocol-surface probes."""

from __future__ import annotations

import asyncio
import subprocess
import sys

import pytest
from fastmcp import Client

from tdaq_contracts import ALLOWED_READ_ONLY_EFFECTS, EffectClass, check_envelope
from tdaq_is_live import server, webis
from tdaq_is_live.tools import MAX_CONTROLLERS, MAX_PARTITIONS_CHECKED, is_instant, is_time
from tdaq_runtime.core import tooling

URL = "http://127.0.0.1:8080/info/current/ATLAS/is/RunCtrl/RunCtrl.RootController"

ALL_TOOLS = {
    "list_partitions",
    "list_is_servers",
    "list_is_objects",
    "read_is_object",
    "get_run_state",
    "get_controllers",
    "get_run_info",
    "get_run_timing",
    "get_event_counters",
    "get_partition_overview",
}


def call(name: str, *, profile: str = "full", **kwargs):
    """Invoke a registered tool on a fresh MCP server so `read_only_tool` wrapping runs too."""
    mcp = server.create_server(profile=profile)

    async def _run():
        tools = {t.name: t for t in await mcp.list_tools()}
        return tools[name].fn(**kwargs)

    return asyncio.run(_run())


def _state_obj(state: str):
    return {
        "name": "RunCtrl.RootController",
        "type": "RCStateInfo",
        "updated": "20/11/26 10:00:00",
        "attributes": {"state": state},
        "descriptions": {},
        "source": URL,
    }


# ---------------------------------------------------------------- WP2 probes & server profiles


def test_server_profiles_and_cli_args():
    async def list_names(profile: str) -> set[str]:
        async with Client(server.create_server(profile=profile)) as c:
            return {t.name for t in await c.list_tools()}

    full_names = asyncio.run(list_names("full"))
    assert "trace_error_chain" not in full_names
    assert "explain_tdaq_term" not in full_names
    assert full_names == ALL_TOOLS

    rc_names = asyncio.run(list_names("run_control"))
    assert rc_names == ALL_TOOLS - {"get_event_counters"}

    with pytest.raises(ValueError, match="Unknown server profile"):
        server.create_server(profile="invalid")

    parser = server.build_arg_parser()
    defaults = parser.parse_args([])
    assert defaults.transport == "stdio"
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8001
    assert defaults.profile == "full"

    http_args = parser.parse_args(
        ["--transport", "http", "--host", "0.0.0.0", "--port", "9001", "--profile", "run_control"]
    )
    assert http_args.transport == "http"
    assert http_args.host == "0.0.0.0"
    assert http_args.port == 9001
    assert http_args.profile == "run_control"


def test_protocol_surface_probe_annotations_and_effects():
    """WP2 probe: every tool carries read-only MCP annotations and an allowed read-only effect."""
    mcp = server.create_server(profile="full")

    async def inspect():
        async with Client(mcp) as c:
            client_tools = await c.list_tools()
        local_tools = {t.name: t for t in await mcp.list_tools()}
        return client_tools, local_tools

    client_tools, local_tools = asyncio.run(inspect())
    assert {t.name for t in client_tools} == ALL_TOOLS

    for t in client_tools:
        assert t.annotations is not None, f"{t.name} missing MCP annotations"
        wire = t.annotations.model_dump(by_alias=True)
        assert wire["readOnlyHint"] is True, f"{t.name} must have readOnlyHint=True"
        assert wire["destructiveHint"] is False, f"{t.name} must have destructiveHint=False"
        assert wire["idempotentHint"] is True, f"{t.name} must have idempotentHint=True"

        effect = getattr(local_tools[t.name].fn, "_tdaq_effect", None)
        assert effect in ALLOWED_READ_ONLY_EFFECTS, f"{t.name} has invalid _tdaq_effect={effect!r}"

    assert local_tools["list_partitions"].fn._tdaq_effect is EffectClass.READ_HEAVY
    assert local_tools["get_controllers"].fn._tdaq_effect is EffectClass.READ_HEAVY
    for light in ALL_TOOLS - {"list_partitions", "get_controllers"}:
        assert local_tools[light].fn._tdaq_effect is EffectClass.READ


def test_zero_llm_deps_probe_importing_server():
    """WP2 probe: importing `tdaq_is_live.server` must load zero LLM or TTY libraries."""
    code = (
        "import tdaq_is_live.server\n"
        "import sys\n"
        "bad = [m for m in sys.modules if m.startswith(('langchain', 'langgraph', 'openai', 'readline'))]\n"
        "assert not bad, f'Unexpected modules loaded: {bad}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


# ---------------------------------------------------------------- Discovery tools


def test_list_is_objects_requires_server_and_lists_available_servers(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])
    monkeypatch.setattr(
        webis,
        "list_servers",
        lambda p: [{"name": "RunCtrl", "host": "h1"}, {"name": "RunParams", "host": "h2"}],
    )

    r = call("list_is_objects", partition="atlas", server="")
    check_envelope(r)
    assert r["available"] is False
    assert r["tier"] == 3 and r["vocabulary"] == "is.generic"
    assert r["reason"] == "server_required"
    assert r["partition"] == "ATLAS"
    assert r["available_servers"] == ["RunCtrl", "RunParams"]


def test_list_is_objects_case_insensitive_and_emits_truncation_caveat(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])
    monkeypatch.setattr(webis, "list_servers", lambda p: [{"name": "RunCtrl", "host": "h1"}])
    monkeypatch.setattr(
        webis,
        "list_objects",
        lambda p, s: [
            {"name": f"RunCtrl.App{i}", "type": "RCStateInfo", "time": "20/11/26 10:00:00"}
            for i in range(5)
        ],
    )

    r = call("list_is_objects", partition="atlas", server="RC", limit=2)
    check_envelope(r)
    assert r["available"] is True
    assert r["tier"] == 3 and r["vocabulary"] == "is.generic"
    assert r["partition"] == "ATLAS" and r["server"] == "RunCtrl"
    assert r["total"] == 5 and r["truncated"] is True and len(r["objects"]) == 2
    assert any(c["kind"] == "truncated" for c in r["caveats"])


def test_read_is_object_resolves_aliases_and_sanitizes_html(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(webis, "list_servers", lambda p: [{"name": "RunParams", "host": "h1"}])
    monkeypatch.setattr(
        webis,
        "get_object",
        lambda p, s, o: {
            "name": f"{s}.{o}",
            "type": "LumiBlock",
            "updated": "20/11/26 10:00:00",
            "attributes": {"LumiBlockNumber": 42, "note": "<b>ok</b>"},
            "descriptions": {"LumiBlockNumber": "Current LB"},
            "source": URL,
        },
    )

    r = call("read_is_object", partition="atlas", server="RP", object_name="LB")
    check_envelope(r)
    assert r["available"] is True
    assert r["tier"] == 3 and r["vocabulary"] == "is.generic"
    assert r["name"] == "RunParams.LumiBlock"
    assert r["attributes"]["LumiBlockNumber"] == 42
    assert r["attributes"]["note"] == "ok"


def test_list_partitions_include_states_parallel_and_truncation_caveat(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "test-01"])

    def fake_obj(p, s, o):
        if p == "initial":
            assert o == "DefaultRootController"
            return {
                "name": "RunCtrl.DefaultRootController",
                "type": "RCStateInfo",
                "updated": "20/11/26 10:00:00",
                "attributes": {"state": "RUNNING", "fault": False},
                "descriptions": {},
                "source": URL,
            }
        return {
            "name": "RunCtrl.RootController",
            "type": "RCStateInfo",
            "updated": "20/11/26 10:00:00",
            "attributes": {"state": "CONNECTED", "fault": False},
            "descriptions": {},
            "source": URL,
        }

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r = call("list_partitions", include_states=True)
    check_envelope(r)
    assert r["available"] is True
    assert r["tier"] == 3 and r["vocabulary"] == "rc.fsm"
    assert r["truncated"] is False and r["caveats"] == []
    assert [x["partition"] for x in r["running"]] == ["initial"]
    assert [x["partition"] for x in r["not_running"]] == ["test-01"]

    # When > MAX_PARTITIONS_CHECKED partitions match, emit structured truncated caveat
    many = [f"part-{i:03d}" for i in range(MAX_PARTITIONS_CHECKED + 2)]
    monkeypatch.setattr(webis, "list_partitions", lambda: many)
    r_trunc = call("list_partitions", include_states=True)
    check_envelope(r_trunc)
    assert r_trunc["truncated"] is True
    assert r_trunc["checked"] == MAX_PARTITIONS_CHECKED
    assert any(c["kind"] == "truncated" for c in r_trunc["caveats"])


# ---------------------------------------------------------------- Run Control & RunParams tools


def test_get_run_state_matches_partition_case_insensitively_and_sets_envelope(monkeypatch):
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
    check_envelope(r)
    assert r["available"] is True
    assert r["tier"] == 3 and r["vocabulary"] == "rc.fsm"
    assert any(item["question"] == "command_sender" for item in r["not_answered"])
    assert r["partition"] == "ATLAS"
    assert r["state"] == "RUNNING" and r["running"] is True
    assert r["is_updated_time"]["cern_local"] == "2026-11-20 10:00:00 CET"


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
            return {
                "name": "RunCtrl.RootController",
                "type": "RCStateInfo",
                "updated": "20/11/26 10:00:00",
                "attributes": {
                    "state": "RUNNING",
                    "busy": True,
                    "fault": False,
                    "transitionTime": 500,
                    "currentTransitionName": "STOP",
                    "lastTransitionName": "START",
                },
                "descriptions": {},
                "source": URL,
            }
        return {
            "name": "RunCtrl.HLT",
            "type": "RCStateInfo",
            "updated": "20/11/26 10:00:00",
            "attributes": {
                "state": "RUNNING",
                "busy": False,
                "fault": True,
                "transitionTime": 4200,
                "lastTransitionName": "START",
                "errorReasons": ["BAD_HOST"],
                "badChildren": ["HLT-1"],
            },
            "descriptions": {},
            "source": URL,
        }

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r = call("get_controllers", partition="atlas")
    check_envelope(r)
    assert r["available"] is True and r["total_controllers"] == 2
    assert r["tier"] == 3 and r["vocabulary"] == "rc.fsm"
    assert r["complete"] is True and r["caveats"] == []
    assert r["faulted_count"] == 1 and r["busy_count"] == 1
    assert r["slowest_transition"]["controller"] == "HLT"
    assert r["slowest_transition"]["transition_time"] == 4200

    busy_only = call("get_controllers", partition="atlas", only_busy=True)
    assert [c["controller"] for c in busy_only["controllers"]] == ["RootController"]


def test_transition_time_unit_comes_from_the_is_description(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial"])
    descr = {"transitionTime": "Time taken by the last transition in milliseconds"}
    obj = {
        "name": "RunCtrl.DefaultRootController",
        "type": "RCStateInfo",
        "updated": "20/11/26 10:00:00.000000",
        "source": URL,
        "attributes": {"state": "RUNNING", "transitionTime": 2177.0},
        "descriptions": descr,
    }
    monkeypatch.setattr(webis, "get_object", lambda p, s, o: obj)
    r = call("get_run_state", partition="initial")
    assert r["transition_time"] == 2177.0
    assert r["transition_time_unit"] == "ms" and r["transition_time_seconds"] == 2.177

    obj["descriptions"] = {}
    r = call("get_run_state", partition="initial")
    assert "transition_time_seconds" not in r
    assert r["transition_time_unit"].startswith("not stated by IS")


def test_unset_is_time_is_not_reported_as_1970(monkeypatch):
    for unset in ("1/1/70 01:00:00", "1/1/70 01:00:00.000000", "01/01/70 01:00:00", ""):
        assert is_time(unset) is None
        assert is_instant(unset) is None
    assert is_time("20/11/26 10:00:00") == "20/11/26 10:00:00"
    assert is_instant("2/3/26 10:00:00")["cern_local"] == "2026-03-02 10:00:00 CET"

    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(
        webis,
        "get_object",
        lambda p, s, o: {
            "name": "RunParams.RunParams",
            "type": "RunParams",
            "updated": "20/11/26 10:00:00",
            "attributes": {
                "run_number": 1,
                "timeSOR": "20/11/26 09:00:00",
                "timeEOR": "1/1/70 01:00:00",
            },
            "descriptions": {},
            "source": URL,
        },
    )
    r = call("get_run_info", partition="ATLAS")
    check_envelope(r)
    assert r["tier"] == 3 and r["vocabulary"] == "is.generic"
    assert r["start_of_run_time"]["cern_local"] == "2026-11-20 09:00:00 CET"
    assert r["end_of_run"] is None and r["end_of_run_time"] is None


def test_partition_absent_from_is_is_reported_as_unavailable(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial"])

    def no_object(*a):
        raise AssertionError("an absent partition must not be queried")

    monkeypatch.setattr(webis, "get_object", no_object)
    for tool_name in ("get_run_state", "get_partition_overview"):
        r = call(tool_name, partition="ATLAS")
        check_envelope(r)
        assert r["available"] is False and r["reason"] == "partition_not_in_is"
        assert r["tier"] == 3 and r["vocabulary"] == "rc.fsm"
        assert "running" not in r and r["requested"] == "ATLAS"
        assert r["available_partitions"] == ["initial"]

    r = call("list_is_servers", partition="ATLAS")
    check_envelope(r)
    assert r["available"] is False and r["reason"] == "partition_not_in_is"
    assert r["tier"] == 3 and r["vocabulary"] == "is.generic"

    for bad in ("", "example", "<partition>"):
        r = call("get_run_state", partition=bad)
        check_envelope(r)
        assert r["available"] is False and "running" not in r


def test_get_run_state_and_overview_handle_possessives_typos_and_gibberish(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS", "OLC"])
    monkeypatch.setattr(webis, "get_object", lambda p, s, o: _state_obj("RUNNING"))

    r_pos = call("get_run_state", partition="ATLAS's")
    assert r_pos["available"] is True and r_pos["partition"] == "ATLAS"

    for typo in ("ATLASs", "ATLS"):
        for tool_name in ("get_run_state", "get_partition_overview"):
            r = call(tool_name, partition=typo)
            check_envelope(r)
            assert r["available"] is False and r["reason"] == "possible_typo"
            assert r["suggestions"] == ["ATLAS"] and "running" not in r

    for tool_name in ("get_run_state", "get_partition_overview"):
        r = call(tool_name, partition="4")
        check_envelope(r)
        assert r["available"] is False and r["reason"] == "partition_not_in_is"
        assert "running" not in r and "suggestions" not in r


def test_run_state_header_and_physics_standby_mode_follow_atlas_js(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    r4p: dict[str, object] = {"value": True}
    state = {"value": "RUNNING"}

    def fake_obj(p, s, o):
        if o == "Ready4Physics":
            if r4p["value"] is None:
                raise webis.WebisError("not_found", "No such object", URL)
            return {
                "name": "RunParams.Ready4Physics",
                "type": "Ready4PhysicsInfo",
                "updated": "20/11/26 10:00:00",
                "attributes": {"ready4physics": r4p["value"]},
                "descriptions": {},
                "source": URL,
            }
        return _state_obj(state["value"])

    monkeypatch.setattr(webis, "get_object", fake_obj)

    r = call("get_run_state", partition="ATLAS")
    assert r["mode"] == "Physics" and r["header"] == "ATLAS is running in Physics mode"

    r4p["value"] = "False"
    r = call("get_run_state", partition="ATLAS")
    assert r["mode"] == "StandBy" and r["header"] == "ATLAS is running in StandBy mode"

    r4p["value"] = None
    r = call("get_run_state", partition="ATLAS")
    assert r["mode"] is None and "unknown" in r["header"] and "not_found" in r["mode_note"]

    state["value"] = "CONFIGURED"
    r = call("get_run_state", partition="ATLAS")
    assert r["header"] == "ATLAS is not running (RC state=CONFIGURED)" and "mode" not in r

    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial"])
    r = call("get_run_state", partition="ATLAS")
    assert r["available"] is False and r["reason"] == "partition_not_in_is" and "running" not in r


def test_controller_counts_and_caveats_when_incomplete(monkeypatch):
    """A fault in controller 101 must not come back as '0 faulted', and emits incomplete_scan."""
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])
    names = [f"App{i:03d}" for i in range(MAX_CONTROLLERS + 1)]
    monkeypatch.setattr(
        webis,
        "list_objects",
        lambda p, s: [
            {"name": f"RunCtrl.{n}", "type": "RCStateInfo", "time": "20/11/26 10:00:00"}
            for n in names
        ],
    )

    def fake_obj(p, s, o):
        return {
            "name": f"RunCtrl.{o}",
            "type": "RCStateInfo",
            "updated": "20/11/26 10:00:00",
            "attributes": {"state": "RUNNING", "fault": o == names[-1], "busy": False},
            "descriptions": {},
            "source": URL,
        }

    monkeypatch.setattr(webis, "get_object", fake_obj)
    r = call("get_controllers", partition="ATLAS")
    check_envelope(r)
    assert r["complete"] is False and r["checked"] == MAX_CONTROLLERS
    assert r["faulted_count"] is None and r["faulted_in_checked"] == 0
    assert "not totals" in r["note"]
    assert any(c["kind"] == "incomplete_scan" for c in r["caveats"])

    r_narrow = call("get_controllers", partition="ATLAS", name_contains=names[-1])
    check_envelope(r_narrow)
    assert r_narrow["complete"] is True and r_narrow["faulted_count"] == 1
    assert r_narrow["caveats"] == []

    # Unreadable controller also triggers complete=False + incomplete_scan caveat
    monkeypatch.setattr(
        webis,
        "list_objects",
        lambda p, s: [
            {"name": "RunCtrl.Good", "type": "RCStateInfo", "time": "20/11/26 10:00:00"},
            {"name": "RunCtrl.Broken", "type": "RCStateInfo", "time": "20/11/26 10:00:00"},
        ],
    )

    def flaky_obj(p, s, o):
        if o == "Broken":
            raise webis.WebisError("unreachable", "timeout", URL)
        return _state_obj("RUNNING")

    monkeypatch.setattr(webis, "get_object", flaky_obj)
    r_unreadable = call("get_controllers", partition="ATLAS")
    check_envelope(r_unreadable)
    assert r_unreadable["complete"] is False
    assert r_unreadable["unreadable"] == ["Broken"]
    assert any(c["kind"] == "incomplete_scan" for c in r_unreadable["caveats"])

    # Empty match list still passes ProvenanceEnvelope (available=False requires non-empty reason)
    r_empty = call("get_controllers", partition="ATLAS", name_contains="NoMatch")
    check_envelope(r_empty)
    assert r_empty["available"] is False and r_empty["reason"] == "no_matching_controllers"


def test_run_timing_event_counters_and_overview_envelopes(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["ATLAS"])

    def fake_obj(p, s, o):
        if (s, o) == ("RunParams", "LumiBlock"):
            return {
                "name": "RunParams.LumiBlock",
                "type": "LumiBlock",
                "updated": "20/11/26 10:00:00",
                "attributes": {
                    "RunNumber": 500001,
                    "LumiBlockNumber": 12,
                    "Time": 1_763_632_800_000_000_000,
                },
                "descriptions": {},
                "source": URL,
            }
        if (s, o) == ("RunParams", "RunInfo"):
            return {
                "name": "RunParams.RunInfo",
                "type": "RunInfo",
                "updated": "20/11/26 10:00:00",
                "attributes": {"activeTime": 3661},
                "descriptions": {},
                "source": URL,
            }
        if (s, o) == ("RunParams", "RunParams"):
            return {
                "name": "RunParams.RunParams",
                "type": "RunParams",
                "updated": "20/11/26 10:00:00",
                "attributes": {"run_number": 500001, "timeSOR": "20/11/26 09:00:00"},
                "descriptions": {},
                "source": URL,
            }
        if (s, o) == ("DF", "HLTSV.Events"):
            return {
                "name": "DF.HLTSV.Events",
                "type": "HLTSVEvents",
                "updated": "20/11/26 10:00:00",
                "attributes": {"LVL1Events": 10000},
                "descriptions": {},
                "source": URL,
            }
        if (s, o) == ("RunCtrl", "RootController"):
            return _state_obj("CONNECTED")
        raise webis.WebisError("not_found", "No such object", URL)

    monkeypatch.setattr(webis, "get_object", fake_obj)

    timing = call("get_run_timing", partition="ATLAS")
    check_envelope(timing)
    assert timing["available"] is True
    assert timing["tier"] == 3 and timing["vocabulary"] == "is.generic"
    assert timing["lumiblock"]["lumiblock"] == 12
    assert timing["active_time"]["hhmmss"] == "01:01:01"

    counters = call("get_event_counters", partition="ATLAS")
    check_envelope(counters)
    assert counters["available"] is True
    assert counters["tier"] == 3 and counters["vocabulary"] == "is.generic"
    assert counters["l1_triggers"]["value"] == 10000
    assert counters["recorded_events"]["available"] is False

    overview = call("get_partition_overview", partition="ATLAS")
    check_envelope(overview)
    assert overview["available"] is True
    assert overview["tier"] == 3 and overview["vocabulary"] == "rc.fsm"
    assert overview["running"] is False

    # All-unavailable counters still satisfy ProvenanceEnvelope
    monkeypatch.setattr(
        webis,
        "get_object",
        lambda p, s, o: (_ for _ in ()).throw(webis.WebisError("not_found", "missing", URL)),
    )
    counters_empty = call("get_event_counters", partition="ATLAS")
    check_envelope(counters_empty)
    assert counters_empty["available"] is False and counters_empty["reason"] == "counters_unavailable"


def test_parallel_tools_record_worker_webis_queries(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])

    def fake_obj(p, s, o):
        tooling.record_query(
            "webis", f"http://127.0.0.1:8080/info/current/{p}/is/{s}/{s}.{o}?format=json"
        )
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
