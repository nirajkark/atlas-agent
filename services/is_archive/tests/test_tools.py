"""Tests for all 18 `tdaq_is_archive` MCP tools, profiles, and WP2 protocol-surface probes."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pytest
from fastmcp import Client

from tdaq_contracts import EffectClass
from tdaq_is_archive import pbeast, server
from tdaq_is_archive.tools import LAST_N_LOOKBACK_DAYS, LAST_N_MAX_CHUNKS, MAX_SHOWN_NAMES
from tdaq_runtime.core import tooling

EXPECTED_DISCOVERY = {
    "pbeast_health",
    "list_partitions",
    "list_classes",
    "list_attributes",
    "list_objects",
    "list_known_series",
    "get_series",
}
EXPECTED_RUN_CONTROL = {
    "get_state_at",
    "get_state_transitions",
    "get_rc_commands",
    "get_state_durations",
    "get_run_at",
    "get_controllers_at",
}
EXPECTED_METRICS = {
    "get_counter_change",
    "get_rates_at",
    "get_rate_statistics",
    "get_stream_rates_at",
    "get_lhc_at",
}
ALL_18_TOOLS = EXPECTED_DISCOVERY | EXPECTED_RUN_CONTROL | EXPECTED_METRICS

EXPECTED_READ_HEAVY = {
    "list_objects",
    "get_state_transitions",
    "get_rc_commands",
    "get_state_durations",
    "get_controllers_at",
    "get_rate_statistics",
    "get_stream_rates_at",
}


def call_tool(mcp, tool_name: str, /, **kwargs):
    async def _run():
        tool = await mcp.get_tool(tool_name)
        return tool.fn(**kwargs)

    return asyncio.run(_run())


def test_protocol_surface_probe_all_18_tools_are_read_only_with_valid_effects():
    """WP2 Protocol-Surface Probe: all 18 tools have read-only MCP hints and READ/READ_HEAVY."""
    mcp = server.create_server("full")

    async def inspect_surface():
        async with Client(mcp) as client:
            wire_tools = await client.list_tools()
        local_tools = {t.name: await mcp.get_tool(t.name) for t in wire_tools}
        return wire_tools, local_tools

    wire_tools, local_tools = asyncio.run(inspect_surface())
    names = {t.name for t in wire_tools}
    assert len(wire_tools) == 18
    assert names == ALL_18_TOOLS

    for t in wire_tools:
        ann = t.annotations
        assert ann is not None, f"{t.name} missing MCP ToolAnnotations"
        assert ann.read_only_hint is True, f"{t.name} must set readOnlyHint=True"
        assert ann.destructive_hint is False, f"{t.name} must set destructiveHint=False"
        assert ann.idempotent_hint is True, f"{t.name} must set idempotentHint=True"
        dumped = ann.model_dump(by_alias=True)
        assert dumped["readOnlyHint"] is True
        assert dumped["destructiveHint"] is False
        assert dumped["idempotentHint"] is True

        effect = getattr(local_tools[t.name].fn, "_tdaq_effect", None)
        assert effect in {EffectClass.READ, EffectClass.READ_HEAVY}, (
            f"{t.name} has invalid _tdaq_effect: {effect!r}"
        )
        expected_effect = EffectClass.READ_HEAVY if t.name in EXPECTED_READ_HEAVY else EffectClass.READ
        assert effect is expected_effect, f"{t.name} expected {expected_effect}, got {effect}"


def test_zero_llm_deps_probe_importing_server_loads_no_llm_or_tty_modules():
    """Zero-LLM-deps Probe: importing `tdaq_is_archive.server` loads zero LLM or TTY libs."""
    code = (
        "import sys\n"
        "import tdaq_is_archive.server\n"
        "mcp = tdaq_is_archive.server.create_server('full')\n"
        "assert mcp is not None\n"
        "forbidden = ('langchain', 'langgraph', 'openai', 'readline')\n"
        "loaded = [m for m in sys.modules if m.startswith(forbidden)]\n"
        "assert not loaded, f'Unexpected modules imported: {loaded}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_profiles_and_no_meaning_layer_or_default_atlas():
    full_mcp = server.create_server("full")
    rc_mcp = server.create_server("run_control")

    async def list_names(m):
        async with Client(m) as c:
            return await c.list_tools()

    full_tools = asyncio.run(list_names(full_mcp))
    rc_tools = asyncio.run(list_names(rc_mcp))

    full_names = {t.name for t in full_tools}
    rc_names = {t.name for t in rc_tools}

    assert full_names == ALL_18_TOOLS
    assert rc_names == (EXPECTED_DISCOVERY | EXPECTED_RUN_CONTROL)
    assert rc_names.isdisjoint(EXPECTED_METRICS)

    for removed in (
        "get_taking_data_at",
        "get_problem_at",
        "get_stable_beams_at",
        "get_rate_anomalies",
        "get_incident_timeline",
        "summarize_period",
        "explain_tdaq_term",
        "get_ros_at",
    ):
        assert removed not in full_names

    # Verify partition-scoped tools have NO default value for `partition`
    for t in full_tools:
        props = (t.input_schema or {}).get("properties", {})
        if "partition" in props:
            assert "default" not in props["partition"], f"{t.name} must not default partition"

    with pytest.raises(ValueError, match="Unknown profile"):
        server.create_server("unknown_profile")


def test_server_cli_arg_parser_supports_transport_and_profile():
    ap = server.build_arg_parser()
    a1 = ap.parse_args([])
    assert a1.transport == "stdio" and a1.host == "127.0.0.1" and a1.port == 8002
    assert a1.profile == "full"

    a2 = ap.parse_args(["--transport", "http", "--host", "0.0.0.0", "--port", "9002", "--profile", "run_control"])
    assert a2.transport == "http" and a2.host == "0.0.0.0" and a2.port == 9002
    assert a2.profile == "run_control"


def test_pbeast_health_and_list_objects_caveats(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "health", lambda: {"healthy": True, "servers": [{"name": "s1"}]})
    h = call_tool(mcp, "pbeast_health", list_servers=True)
    assert h["available"] is True and h["healthy"] is True and h["tier"] == 2
    assert h["servers"] == ["s1"]

    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(pbeast, "classes", lambda p: ["RCStateInfo"])
    monkeypatch.setattr(pbeast, "objects", lambda *a: [f"RunCtrl.App{i}" for i in range(150)])
    r = call_tool(
        mcp,
        "list_objects",
        partition="atlas",
        is_class="rcstateinfo",
        attribute="state",
        start="2025-10-20T08:00",
        end="2025-10-20T09:00",
        timezone="CERN",
    )
    assert r["available"] is True and r["tier"] == 2 and r["vocabulary"] == "is.generic"
    assert r["truncated"] is True and r["total"] == 150 and len(r["names"]) == 100
    assert any(c["kind"] == "truncated" for c in r["caveats"])


def test_get_state_at_matches_partition_case_insensitively_and_rejects_bad(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS", "initial"])
    t_ms = int(datetime(2025, 10, 20, 6, 0, tzinfo=UTC).timestamp() * 1000)
    monkeypatch.setattr(
        pbeast,
        "read_series",
        lambda sid, a, b, prev_seconds=60, regexp=False: [
            {"target": sid, "datapoints": [[t_ms - 10_000, "NONE"], [t_ms + 10_000, "NONE"]]}
        ],
    )

    r = call_tool(mcp, "get_state_at", partition="atlas", time="2025-10-20T08:00", timezone="CERN")
    assert r["available"] is True and r["partition"] == "ATLAS" and r["state"] == "NONE"
    assert r["tier"] == 2 and r["vocabulary"] == "rc.fsm"

    bad = call_tool(mcp, "get_state_at", partition="5", time="2025-10-20T08:00", timezone="CERN")
    assert bad["available"] is False and bad["reason"] == "invalid_partition"
    assert bad["tier"] == 2 and bad["vocabulary"] == "rc.fsm"
    assert bad["available_partitions"] == ["ATLAS", "initial"]

    # Empty data must still produce a valid envelope with reason="no_data"
    monkeypatch.setattr(pbeast, "read_series", lambda *a, **kw: [])
    empty = call_tool(mcp, "get_state_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")
    assert empty["available"] is False and empty["reason"] == "no_data"
    assert empty["tier"] == 2 and empty["vocabulary"] == "rc.fsm"


def test_get_series_rejects_empty_and_placeholder_args_and_validates_class(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(pbeast, "classes", lambda p: ["RCStateInfo", "HLTSV"])

    r1 = call_tool(
        mcp,
        "get_series",
        partition="",
        is_class="",
        attribute="",
        object_name="",
        start="2025-10-20T08:00",
        end="2025-10-20T09:00",
        timezone="CERN",
    )
    assert r1["available"] is False and r1["reason"] == "partition_required"
    assert r1["tier"] == 2 and r1["vocabulary"] == "is.generic"

    r2 = call_tool(
        mcp,
        "get_series",
        partition="atlas",
        is_class="BadClass",
        attribute="state",
        object_name="RunCtrl.RootController",
        start="2025-10-20T08:00",
        end="2025-10-20T09:00",
        timezone="CERN",
    )
    assert r2["available"] is False and r2["reason"] == "invalid_class"

    r3 = call_tool(
        mcp,
        "get_series",
        partition="atlas",
        is_class="rcstateinfo",
        attribute="dummy",
        object_name="RunCtrl.RootController",
        start="2025-10-20T08:00",
        end="2025-10-20T09:00",
        timezone="CERN",
    )
    assert r3["available"] is False and r3["reason"] == "invalid_attribute"


def test_get_state_transitions_supports_interval_and_last_n(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    base = datetime(2025, 7, 11, 20, 30, tzinfo=UTC)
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
    r_all = call_tool(
        mcp,
        "get_state_transitions",
        partition="atlas",
        start="2025-07-11T22:30",
        end="2025-07-11T23:30",
        timezone="CERN",
    )
    assert r_all["available"] is True and r_all["mode"] == "interval"
    assert r_all["tier"] == 2 and r_all["vocabulary"] == "rc.fsm"
    assert r_all["partition"] == "ATLAS" and r_all["total"] == 5 and len(r_all["transitions"]) == 5

    # 2) Interval + last_n mode: last 2 transitions inside the interval
    r_slice = call_tool(
        mcp,
        "get_state_transitions",
        partition="atlas",
        start="2025-07-11T22:30",
        end="2025-07-11T23:30",
        timezone="CERN",
        last_n=2,
    )
    assert r_slice["available"] is True and r_slice["mode"] == "interval_last_n"
    assert r_slice["returned"] == 2
    assert [t["to_state"] for t in r_slice["transitions"]] == ["GTHSTOPPED", "CONNECTED"]

    # 3) Backward last_n mode (no start, only end + last_n=3)
    r_back = call_tool(
        mcp,
        "get_state_transitions",
        partition="atlas",
        end="2025-07-11T23:30",
        timezone="CERN",
        last_n=3,
    )
    assert r_back["available"] is True and r_back["mode"] == "last_n"
    assert r_back["returned"] == 3
    assert [t["to_state"] for t in r_back["transitions"]] == [
        "SFOSTOPPED",
        "GTHSTOPPED",
        "CONNECTED",
    ]


def test_get_rc_commands_merges_transitions_and_commands_with_not_answered(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    base = datetime(2025, 10, 20, 6, 0, tzinfo=UTC)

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
    r = call_tool(
        mcp,
        "get_rc_commands",
        partition="atlas",
        start="2025-10-20T08:00",
        end="2025-10-20T08:30",
        timezone="CERN",
        last_n=3,
    )
    assert r["available"] is True and r["partition"] == "ATLAS"
    assert r["tier"] == 2 and r["vocabulary"] == "rc.fsm"
    assert [c["name"] for c in r["commands"]] == ["CONFIGURE", "DISABLE", "START"]
    assert "does not record who sent" in r["sender_note"]
    assert r["not_answered"] == [
        {
            "question": "command_sender",
            "why": (
                "IS RCStateInfo does not record sender identity; "
                "check Run Control logs, ERS, or Access Manager."
            ),
        }
    ]


def test_queries_made_in_worker_threads_reach_the_verbose_log():
    """`-v` must print every P-BEAST query, also those made by `parallel_map` worker threads."""
    tooling._reset_queries()
    tooling.parallel_map(["a", "b", "c"], lambda k: tooling.record_query("pbeast", f"q-{k}"))
    got = sorted(q["url"] for q in tooling._pop_queries())
    assert got == ["q-a", "q-b", "q-c"]


def test_get_state_at_summary_says_when_running_started(monkeypatch):
    """Not running at 08:00, entered RUNNING at 08:16:28 CERN time."""
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    t_ms = int(datetime(2025, 10, 20, 6, 0, tzinfo=UTC).timestamp() * 1000)
    run_ms = int(datetime(2025, 10, 20, 6, 16, 28, tzinfo=UTC).timestamp() * 1000)
    monkeypatch.setattr(
        pbeast,
        "read_series",
        lambda sid, a, b, prev_seconds=60, regexp=False: [
            {
                "target": sid,
                "datapoints": [[t_ms - 10_000, "NONE"], [t_ms + 10_000, "NONE"], [run_ms, "RUNNING"]],
            }
        ],
    )
    r = call_tool(mcp, "get_state_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN")
    assert r["summary"] == (
        "ATLAS was not running at 2025-10-20 08:00:00 CEST (state NONE); "
        "it entered RUNNING at 2025-10-20 08:16:28 CEST."
    )
    r = call_tool(mcp, "get_state_at", partition="ATLAS", time="2025-10-20T08:20", timezone="CERN")
    assert r["summary"] == "ATLAS was RUNNING at 2025-10-20 08:20:00 CEST."


def test_controllers_at_refuses_a_regex_query_over_a_big_partition_with_caveats(monkeypatch):
    """No regexps over big partitions: count the controllers first, ask for one if too many."""
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    monkeypatch.setattr(pbeast, "objects", lambda *a: [f"RunCtrl.App{i}" for i in range(101)])
    t_ms = int(datetime(2025, 10, 20, 6, 0, tzinfo=UTC).timestamp() * 1000)
    calls = []

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        calls.append((sid, regexp))
        value = {"state": "RUNNING", "fault": True}.get(sid.split(".")[2])
        return [{"target": sid, "datapoints": [[t_ms - 5_000, value]]}] if value is not None else []

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    r = call_tool(
        mcp, "get_controllers_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN"
    )
    assert r["available"] is False and r["reason"] == "too_many_objects"
    assert r["tier"] == 2 and r["vocabulary"] == "rc.fsm"
    assert any(c["kind"] == "capped" for c in r["caveats"])
    assert calls == []
    assert r["total_controllers"] == 101 and "not the archive's" in r["detail"]
    assert r["controller_names"][0] == "App0" and len(r["controller_names"]) == MAX_SHOWN_NAMES
    assert r["names_truncated"] is True and r["total_is_minimum"] is False

    monkeypatch.setattr(
        pbeast, "objects", lambda *a: [f"RunCtrl.App{i}" for i in range(pbeast.MAX_NAMES)]
    )
    r = call_tool(
        mcp, "get_controllers_at", partition="ATLAS", time="2025-10-20T08:00", timezone="CERN"
    )
    assert r["total_is_minimum"] is True and f"at least {pbeast.MAX_NAMES}" in r["detail"]

    r = call_tool(
        mcp,
        "get_controllers_at",
        partition="ATLAS",
        time="2025-10-20T08:00",
        timezone="CERN",
        controller="RunCtrl.HLT",
    )
    assert r["available"] is True and r["total_controllers"] == 1
    assert r["tier"] == 2 and r["vocabulary"] == "rc.fsm"
    assert r["controllers"][0] == {
        "controller": "HLT",
        "state": "RUNNING",
        "fault": True,
        "busy": None,
        "transition_time": None,
        "last_transition": None,
        "current_transition": None,
    }
    assert calls and not any(regexp for _, regexp in calls)
    assert all(sid.endswith(".RunCtrl.HLT") for sid, _ in calls)


def test_last_n_search_reach_is_bounded():
    assert LAST_N_MAX_CHUNKS <= 6 and LAST_N_LOOKBACK_DAYS <= 31


def test_get_series_reads_a_named_series_or_an_explicit_one(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS", "initial"])
    monkeypatch.setattr(pbeast, "classes", lambda p: ["RCStateInfo"])
    t_ms = int(datetime(2025, 10, 20, 6, 10, tzinfo=UTC).timestamp() * 1000)
    seen = []

    def fake_read(sid, a, b, prev_seconds=60, regexp=False):
        seen.append(sid)
        return [{"target": sid, "datapoints": [[t_ms, 1]]}]

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    kw = dict(start="2025-10-20T08:00", end="2025-10-20T08:30", timezone="CERN")
    r = call_tool(mcp, "get_series", partition="atlas", name="stable_beams", **kw)
    assert r["available"] is True and r["tier"] == 2 and r["vocabulary"] == "is.generic"
    assert seen[-1] == "initial.DdcIntInfo.value.LHC.StableBeamsFlag"

    r = call_tool(mcp, "get_series", partition="atlas", name="rc_state", **kw)
    assert seen[-1] == "ATLAS.RCStateInfo.state.RunCtrl.RootController"

    r = call_tool(
        mcp,
        "get_series",
        partition="atlas",
        is_class="rcstateinfo",
        attribute="fault",
        object_name="RunCtrl.RootController",
        **kw,
    )
    assert seen[-1] == "ATLAS.RCStateInfo.fault.RunCtrl.RootController"

    r = call_tool(mcp, "get_series", partition="atlas", name="nonsense", **kw)
    assert r["available"] is False and r["reason"] == "unknown_series" and r["tier"] == 2


def test_metrics_tools_envelope_and_caveats(monkeypatch):
    mcp = server.create_server("full")
    monkeypatch.setattr(pbeast, "partitions", lambda: ["ATLAS"])
    t0 = datetime(2025, 10, 20, 6, 0, tzinfo=UTC)
    t0_ms = int(t0.timestamp() * 1000)
    t1_ms = int((t0 + timedelta(minutes=30)).timestamp() * 1000)

    # Counter reset triggers caveat
    monkeypatch.setattr(
        pbeast,
        "read_series",
        lambda sid, a, b, prev_seconds=60, regexp=False: [
            {"target": sid, "datapoints": [[t0_ms, 500], [t1_ms, 100]]}
        ],
    )
    rc = call_tool(
        mcp,
        "get_counter_change",
        counter="l1_triggers",
        partition="atlas",
        start="2025-10-20T08:00",
        end="2025-10-20T08:30",
        timezone="CERN",
    )
    assert rc["available"] is True and rc["resets"] == 1 and rc["change"] is None
    assert rc["tier"] == 2 and rc["vocabulary"] == "is.generic"
    assert any(c["kind"] == "counter_reset" for c in rc["caveats"])

    # Empty data on metrics tools must return valid ProvenanceEnvelope with reason="no_data"
    monkeypatch.setattr(pbeast, "read_series", lambda *a, **kw: [])
    for name, kwargs in (
        ("get_rates_at", {"partition": "atlas", "time": "2025-10-20T08:00", "timezone": "CERN"}),
        (
            "get_stream_rates_at",
            {"partition": "atlas", "time": "2025-10-20T08:00", "timezone": "CERN"},
        ),
        ("get_lhc_at", {"time": "2025-10-20T08:00", "timezone": "CERN"}),
        (
            "get_state_durations",
            {
                "partition": "atlas",
                "start": "2025-10-20T08:00",
                "end": "2025-10-20T08:30",
                "timezone": "CERN",
            },
        ),
        ("get_run_at", {"partition": "atlas", "time": "2025-10-20T08:00", "timezone": "CERN"}),
    ):
        res = call_tool(mcp, name, **kwargs)
        assert res["available"] is False and res["reason"] == "no_data" and res["tier"] == 2
