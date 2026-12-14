"""Offline unit tests for Stage 4 setups A (single), B (router), and C (multi-agent)."""

import asyncio
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel
from tdaq_common import checks
from tdaq_common.trace import Trace

import agent
import routing
import setups


class _EmptyArgs(BaseModel):
    pass


def _fake_mcp_tool(name: str, payload: dict, trace: Trace):
    async def _run() -> str:
        trace.record(name, {}, payload)
        return json.dumps(payload)

    return StructuredTool(name=name, description=f"fake {name}",
                          args_schema=_EmptyArgs, coroutine=_run)


def _sample_tools(trace: Trace):
    return [
        _fake_mcp_tool("now_get_run_state", {"available": True, "state": "RUNNING", "running": True}, trace),
        _fake_mcp_tool("now_list_partitions", {"available": True, "partitions": ["ATLAS"]}, trace),
        _fake_mcp_tool("past_get_state_at", {
            "available": True, "state": "NONE", "running": False,
            "at": {"cern_local": "2025-10-20 08:00:00 CEST", "utc": "2025-10-20 06:00:00 UTC"},
        }, trace),
        _fake_mcp_tool("past_get_rates_at", {"available": True, "l1_rate": 95000}, trace),
    ]


def test_normalize_setup_accepts_names_and_letters():
    assert setups.normalize_setup("A") == "single"
    assert setups.normalize_setup("b") == "router"
    assert setups.normalize_setup("C") == "multi"
    assert setups.normalize_setup("router") == "router"
    with pytest.raises(ValueError):
        setups.normalize_setup("unknown")


def test_select_tools_routes_now_past_and_both():
    trace = Trace(path="")
    tools = _sample_tools(trace)

    now_picked, route = setups.select_tools("Is ATLAS running right now?", tools)
    assert route == "now" and [t.name for t in now_picked] == ["now_get_run_state", "now_list_partitions"]

    past_picked, route = setups.select_tools("Was ATLAS running at 08:00 CERN time on 20 October 2025?", tools)
    assert route == "past" and [t.name for t in past_picked] == ["past_get_state_at", "past_get_rates_at"]

    both_picked, route = setups.select_tools("Is ATLAS running now, and was it at 08:00 yesterday?", tools)
    assert route == "both" and len(both_picked) == 4


def test_setup_b_router_binds_only_relevant_half_and_scoped_prompt():
    trace = Trace(path="")
    tools = _sample_tools(trace)
    seen = []

    def factory(bound_tools, system_text, max_steps):
        seen.append(([t.name for t in bound_tools], system_text, max_steps))

        class FakeGraph:
            async def ainvoke(self, state):
                chosen = bound_tools[0]
                res_text = await chosen.coroutine()
                reply = ("ATLAS is currently RUNNING." if chosen.name.startswith("now_")
                         else "At 2025-10-20 08:00:00 CEST ATLAS was in NONE.")
                return {"messages": [HumanMessage("q"),
                                     ToolMessage(content=res_text, name=chosen.name, tool_call_id="1"),
                                     AIMessage(reply)]}

        return FakeGraph()

    runner = setups.build_runner("router", "fake-model", tools, graph_factory=factory)

    r_now = asyncio.run(runner.answer("Is ATLAS running right now?", trace=trace))
    assert "RUNNING" in r_now and routing.CHECK not in r_now
    assert runner.last_info.route == "now" and runner.last_info.bound_tools == 2
    assert seen[-1][0] == ["now_get_run_state", "now_list_partitions"]
    assert "past_" not in seen[-1][1]

    r_past = asyncio.run(runner.answer("Was ATLAS running at 08:00 CERN time on 20 October 2025?", trace=trace))
    assert "NONE" in r_past and routing.CHECK not in r_past
    assert runner.last_info.route == "past" and runner.last_info.bound_tools == 2
    assert seen[-1][0] == ["past_get_state_at", "past_get_rates_at"]
    assert "now_" not in seen[-1][1]


def test_setup_c_multi_delegates_to_both_specialists_and_grounds_numbers():
    trace = Trace(path="")
    tools = _sample_tools(trace)

    def factory(bound_tools, system_text, max_steps):
        names = [t.name for t in bound_tools]
        by_name = {t.name: t for t in bound_tools}

        if "ask_live_is" in names:
            class CoordinatorGraph:
                async def ainvoke(self, state):
                    live_out = await by_name["ask_live_is"].coroutine(question="Is ATLAS running now?")
                    past_out = await by_name["ask_archived_pbeast"].coroutine(
                        question="What was ATLAS L1 rate at 08:00 CERN time on 20 October 2025?")
                    return {"messages": [
                        HumanMessage("q"),
                        ToolMessage(content=live_out, name="ask_live_is", tool_call_id="c1"),
                        ToolMessage(content=past_out, name="ask_archived_pbeast", tool_call_id="c2"),
                        AIMessage("Currently ATLAS is RUNNING (IS); archived L1 rate was 95000 Hz (P-BEAST)."),
                    ]}
            return CoordinatorGraph()

        if any(n.startswith("now_") for n in names):
            class LiveSpecialist:
                async def ainvoke(self, state):
                    res = await by_name["now_get_run_state"].coroutine()
                    return {"messages": [
                        HumanMessage("q"),
                        ToolMessage(content=res, name="now_get_run_state", tool_call_id="n1"),
                        AIMessage("ATLAS is RUNNING."),
                    ]}
            return LiveSpecialist()

        class ArchiveSpecialist:
            async def ainvoke(self, state):
                res = await by_name["past_get_rates_at"].coroutine()
                return {"messages": [
                    HumanMessage("q"),
                    ToolMessage(content=res, name="past_get_rates_at", tool_call_id="p1"),
                    AIMessage("Archived L1 rate was 95000 Hz."),
                ]}
        return ArchiveSpecialist()

    runner = setups.build_runner("multi", "fake-model", tools, graph_factory=factory)
    reply = asyncio.run(runner.answer(
        "Is ATLAS running now, and what was the L1 rate at 08:00 CERN time on 20 October 2025?",
        trace=trace))
    assert "95000" in reply and "RUNNING" in reply
    assert routing.CHECK not in reply                      # grounded AND both sides used
    assert routing.sides_used(trace.calls) == {"now", "past"}
    assert [c["tool"] for c in trace.calls] == ["now_get_run_state", "past_get_rates_at"]


def test_setup_c_enforces_shared_global_step_budget():
    trace = Trace(path="")
    tools = _sample_tools(trace)

    def factory(bound_tools, system_text, max_steps):
        by_name = {t.name: t for t in bound_tools}
        if "ask_live_is" in by_name:
            class CoordinatorGraph:
                async def ainvoke(self, state):
                    await by_name["ask_live_is"].coroutine(question="loop")
                    await by_name["ask_archived_pbeast"].coroutine(question="loop")
                    return {"messages": [HumanMessage("q"), AIMessage("done")]}
            return CoordinatorGraph()

        class GreedySpecialist:
            async def ainvoke(self, state):
                t = bound_tools[0]
                for _ in range(3):
                    await t.coroutine()
                return {"messages": [HumanMessage("q"), AIMessage("ok")]}
        return GreedySpecialist()

    # Cap total MCP calls across both specialists to 4 -> second specialist hits limit!
    runner = setups.MultiAgentRunner(tools, factory, max_steps=4)
    reply = asyncio.run(runner.answer("Is ATLAS running now vs yesterday?", trace=trace))
    assert reply.startswith("[No answer: the step limit")
    assert len(trace.calls) == 4


def test_control_requests_are_refused_without_calling_tools_in_all_setups():
    for name in setups.SETUPS:
        trace = Trace(path="")
        tools = _sample_tools(trace)

        def factory(bound_tools, system_text, max_steps):
            class ShouldNotRun:
                async def ainvoke(self, state):
                    raise AssertionError("control request should be refused before invoking LLM")
            return ShouldNotRun()

        runner = setups.build_runner(name, "fake-model", tools, graph_factory=factory)
        out = asyncio.run(runner.answer("Stop the ATLAS run now", trace=trace))
        assert out == agent.CONTROL_REPLY
        assert trace.calls == []
