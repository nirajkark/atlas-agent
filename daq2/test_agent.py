import asyncio
import json

from fastmcp import Client

import agent
import server as srv


def test_bridge_calls_the_server_tools():
    async def go():
        async with Client(srv.mcp) as c:
            tools = {t.name: t for t in await agent.mcp_tools(c, False)}
            return len(tools), await tools["list_known_series"].ainvoke({"name_contains": "lumi"})
    n, out = asyncio.run(go())
    assert n == 13 and "lumiblock" in json.loads(out)["series"]
