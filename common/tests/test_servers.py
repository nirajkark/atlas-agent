import json

from fastmcp import FastMCP

from tdaq_common import servers


class Boom(Exception):
    pass


def test_cut_long_text_and_lists():
    r = servers.cut({"msg": "x" * 1000, "xs": list(range(300)), "n": 5})
    assert r["msg"].endswith("[cut, 1000 characters]") and len(r["msg"]) < 700
    assert len(r["xs"]) == servers.MAX_ITEMS + 1 and r["n"] == 5


def test_tool_errors_become_unavailable_and_calls_are_logged(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("TDAQ_SERVER_LOG", str(log))
    tool = servers.read_only_tool(FastMCP("t"), Boom, lambda e: {"available": False,
                                                               "reason": str(e)})

    @tool
    def f(x: int) -> dict:
        raise Boom("no_data")

    assert f(x=1) == {"available": False, "reason": "no_data"}
    line = json.loads(log.read_text())
    assert line["tool"] == "f" and line["reason"] == "no_data" and line["args"] == {"x": 1}


def test_cut_caps_dict_keys_preserves_list_dict_type_and_supports_async():
    """ISS-029: dict keys capped, list[dict] gets dict sentinel, async tool supported, OSError safe."""
    import asyncio
    big_dict = {f"k{i}": i for i in range(150)}
    out = servers.cut(big_dict)
    assert out["_truncated_keys"] == 50 and len(out) == servers.MAX_KEYS + 1

    dict_list = [{"id": i} for i in range(205)]
    out_list = servers.cut(dict_list)
    assert len(out_list) == servers.MAX_ITEMS + 1 and isinstance(out_list[-1], dict)

    tool = servers.read_only_tool(FastMCP("t2"), Boom, lambda e: {"available": False, "reason": str(e)})

    @tool
    async def af(x: int) -> dict:
        return {"available": True, "x": x}

    assert asyncio.run(af(x=7)) == {"available": True, "x": 7}


def test_sanitize_text_strips_html_and_controls():
    from tdaq_common import tdaq
    raw = "<b>Beam</b><BR/>Dump &amp; test\x00\x07<script>alert(1)</script>"
    clean = tdaq.sanitize_text(raw)
    assert "<" not in clean and "\x00" not in clean and "Beam / Dump & testalert(1)" == clean


def test_trace_isolates_concurrent_async_tasks():
    """ISS-019: ContextVar-backed Trace keeps concurrent async call lists isolated."""
    import asyncio
    from tdaq_common.trace import Trace

    tr = Trace(path="")

    async def worker(tag: str):
        tr.start()
        tr.record(f"tool_{tag}_1", {}, {"available": True})
        await asyncio.sleep(0.01)
        tr.record(f"tool_{tag}_2", {}, {"available": True})
        return [c["tool"] for c in tr.calls]

    async def go():
        return await asyncio.gather(worker("A"), worker("B"))

    a, b = asyncio.run(go())
    assert a == ["tool_A_1", "tool_A_2"] and b == ["tool_B_1", "tool_B_2"]


def test_parallel_map_preserves_order_and_records_worker_debug_queries():
    tool = servers.read_only_tool(FastMCP("t3"), Boom, lambda e: {"available": False, "reason": str(e)})

    @tool
    def fetch_many() -> dict:
        out = servers.parallel_map(["c", "a", "b"], lambda k: (
            servers.record_query("webis", f"http://webis/{k}"),
            k.upper(),
        )[1])
        return {"available": True, "order": list(out.keys()), "values": out}

    res = fetch_many()
    assert res["order"] == ["c", "a", "b"]
    assert res["values"] == {"c": "C", "a": "A", "b": "B"}
    urls = sorted(q["url"] for q in res["_debug_queries"])
    assert urls == ["http://webis/a", "http://webis/b", "http://webis/c"]
    assert servers.query_buffer() is None


def test_enforce_byte_cap_has_no_dead_conclusion_key():
    huge = {"available": True, "reason": "ok", "source": "http://x", "payload": {"k": "x" * 1000}}
    capped = servers._enforce_byte_cap(huge, max_bytes=50)
    assert "conclusion" not in capped
    assert capped["available"] is True and capped["source"] == "http://x"
