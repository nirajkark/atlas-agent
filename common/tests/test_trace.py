"""Tests for tdaq_common.trace: async task isolation and post-asyncio.run visibility."""

import asyncio

from tdaq_common.trace import Trace


def test_trace_calls_visible_after_asyncio_run():
    trace = Trace(path="")

    async def work():
        trace.start()
        trace.record("now_get_run_state", {"partition": "ATLAS"}, {"available": True})

    asyncio.run(work())
    assert [c["tool"] for c in trace.calls] == ["now_get_run_state"]


def test_trace_isolates_concurrent_async_tasks():
    trace = Trace(path="")
    seen = {}

    async def worker(tag: str, delay: float):
        trace.start()
        trace.record(f"tool_{tag}_1", {}, {"available": True})
        await asyncio.sleep(delay)
        trace.record(f"tool_{tag}_2", {}, {"available": True})
        seen[tag] = [c["tool"] for c in trace.calls]

    async def run_both():
        await asyncio.gather(worker("a", 0.02), worker("b", 0.01))

    asyncio.run(run_both())
    assert seen["a"] == ["tool_a_1", "tool_a_2"]
    assert seen["b"] == ["tool_b_1", "tool_b_2"]
