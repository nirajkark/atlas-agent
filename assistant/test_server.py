import asyncio

from fastmcp import Client

import backends
import server


def names():
    async def go():
        async with Client(server.mcp) as c:
            return [t.name for t in await c.list_tools()]
    return asyncio.run(go())


def tool_names(mod):
    async def go():
        async with Client(mod.mcp) as c:
            return [t.name for t in await c.list_tools()]
    return asyncio.run(go())


def test_every_tool_of_both_servers_with_its_prefix():
    now = {f"now_{n}" for n in tool_names(backends.daq1())}
    past = {f"past_{n}" for n in tool_names(backends.daq2())}
    assert set(names()) == now | past
    assert len(now) == 12 and len(past) == 28 and len(names()) == 40
    assert "now_list_partitions" in now and "past_list_partitions" in past   # same name, kept apart


def test_every_tool_stays_read_only():
    async def go():
        async with Client(server.mcp) as c:
            return await c.list_tools()
    for t in asyncio.run(go()):
        assert t.annotations and t.annotations.read_only_hint is True, t.name
        assert t.annotations.destructive_hint is not True, t.name


def call(name, **args):
    async def go():
        async with Client(server.mcp) as c:
            return (await c.call_tool(name, args)).structured_content
    return asyncio.run(go())


def test_now_tools_reach_is_and_past_tools_reach_the_archive(monkeypatch):
    import sys
    monkeypatch.setattr(sys.modules["webis"], "list_partitions", lambda timeout=5.0: ["ATLAS", "initial"])
    now = call("now_list_partitions")
    assert now["available"] and now["partitions"] == ["ATLAS", "initial"]
    past = call("past_list_known_series", name_contains="lumi")     # catalogue, no network
    assert past["available"] and "lumiblock" in past["series"]


def test_an_unreachable_webis_is_unknown_not_an_error(monkeypatch):
    import sys
    w = sys.modules["webis"]
    def down(timeout=5.0):
        raise w.WebisError("unreachable", "connection refused", "http://127.0.0.1:8080/info/current")
    monkeypatch.setattr(w, "list_partitions", down)
    r = call("now_list_partitions")
    assert r["available"] is False and "unreachable" in str(r)


def test_now_tools_answer_from_a_webis_recording(tmp_path, monkeypatch):
    backends.daq1()                          # puts daq1/ on the import path
    import cassette
    import webis
    from fake_webis import FakeWebis
    fake = FakeWebis({"/info/current": (200, ["ATLAS", "initial"])})
    monkeypatch.setattr(webis, "WEBIS_URL", fake.url)
    tape = tmp_path / "scene.json"
    try:
        cassette.start(tape, mode="once")
        live = call("now_list_partitions")
        cassette.stop()
        fake.close()
        cassette.start(tape)
        assert call("now_list_partitions") == live
        assert len(fake.hits) == 1
    finally:
        cassette.stop()
