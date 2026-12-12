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
        assert t.annotations and t.annotations.readOnlyHint is True, t.name
        assert t.annotations.destructiveHint is not True, t.name
