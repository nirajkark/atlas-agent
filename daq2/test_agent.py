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


def test_environment_reaches_the_server(monkeypatch):
    monkeypatch.setenv("PBEAST_URL", "http://localhost:1")
    monkeypatch.setenv("AIGW_API_KEY", "secret")
    env = agent.server_transport().env
    assert env["PBEAST_URL"] == "http://localhost:1"
    assert "AIGW_API_KEY" not in env       # the server does not need the LLM key
