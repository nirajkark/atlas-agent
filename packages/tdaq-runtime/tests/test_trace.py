"""Tests for `tdaq_runtime.agent.trace`: async isolation, JSONL writing, and thread safety."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

from tdaq_runtime.agent.loop import Result
from tdaq_runtime.agent.trace import Trace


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


def test_trace_writes_thread_safe_jsonl_and_reads_env(tmp_path, monkeypatch):
    out_file = tmp_path / "trace.jsonl"
    monkeypatch.setenv("TDAQ_TRACE", str(out_file))
    trace = Trace(model="gpt-oss-20b")

    def write_one(i: int) -> None:
        trace.start()
        trace.record(f"tool_{i}", {"i": i}, {"available": True})
        trace.write(f"question {i}", Result(text=f"answer {i}", checks=[], ungrounded=[]))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write_one, range(12)))

    lines = [json.loads(ln) for ln in out_file.read_text().splitlines()]
    assert len(lines) == 12
    assert {ln["question"] for ln in lines} == {f"question {i}" for i in range(12)}
    assert all(ln["model"] == "gpt-oss-20b" for ln in lines)
