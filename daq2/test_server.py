import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp import Client

import pbeast
import server as srv
from errors import PBeastError

MS0 = 1760940000000        # 2025-10-20 08:00:00 CEST


def call(tool, **args):
    async def go():
        async with Client(srv.mcp) as c:
            return (await c.call_tool(tool, args)).data
    return asyncio.run(go())


def tools():
    async def go():
        async with Client(srv.mcp) as c:
            return await c.list_tools()
    return asyncio.run(go())


def test_all_tools_are_read_only_and_described():
    for t in tools():
        assert t.annotations.read_only_hint is True and t.description


def test_health(server):
    server(body={"healthy": True, "servers": [{"name": "a"}]})
    assert call("pbeast_health", list_servers=True) == {"available": True, "healthy": True,
                                                        "servers": ["a"]}


def test_health_login_redirect(server):
    server(status=302, text="", headers={"location": "https://auth.cern.ch"})
    r = call("pbeast_health")
    assert r["available"] is False and r["reason"] == "auth_required"


def test_list_partitions_filter(server):
    server(body={"list": ["ATLAS", "initial"]})
    assert call("list_partitions", name_contains="atl")["names"] == ["ATLAS"]


def test_truncated_listing_is_flagged(server):
    server(body={"list": [f"C{i}" for i in range(500)]})
    r = call("list_classes", partition="ATLAS")
    assert len(r["names"]) == 100 and r["truncated"] is True
