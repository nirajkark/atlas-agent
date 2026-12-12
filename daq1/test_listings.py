"""Webis listings of an unexpected shape are reported, not raised as AttributeError."""

import asyncio

import pytest
from fastmcp import Client

import server
import webis


def call(tool, **args):
    async def go():
        async with Client(server.mcp) as c:
            r = await c.call_tool(tool, args, raise_on_error=False)
            return r.is_error, (r.content if r.is_error else r.data)
    return asyncio.run(go())


def test_listings_must_be_lists_of_the_expected_type(monkeypatch):
    monkeypatch.setattr(webis, "_get_json", lambda url, timeout: [{"name": "x"}])
    with pytest.raises(webis.WebisError) as e:
        webis.list_partitions()
    assert e.value.code == "bad_response"
    monkeypatch.setattr(webis, "_get_json", lambda url, timeout: ["initial"])
    assert webis.list_partitions() == ["initial"]
    with pytest.raises(webis.WebisError):
        webis.list_servers("ATLAS")
    monkeypatch.setattr(webis, "_get_json", lambda url, timeout: [{"name": "RunCtrl"}])
    assert webis.list_servers("ATLAS") == [{"name": "RunCtrl"}]
    assert webis.list_objects("ATLAS", "RunCtrl") == [{"name": "RunCtrl"}]


@pytest.mark.parametrize("reply", [{"unexpected": 1}, [["RunCtrl"]]])
@pytest.mark.parametrize("tool,args", [("list_partitions", {}),
                                       ("list_is_servers", {"partition": "ATLAS"}),
                                       ("list_is_objects", {"partition": "ATLAS",
                                                            "server": "RunCtrl"})])
def test_listing_tools_report_an_odd_reply(monkeypatch, reply, tool, args):
    monkeypatch.setattr(webis, "_get_json", lambda url, timeout: reply)
    is_error, r = call(tool, **args)
    assert not is_error, r
    assert r["available"] is False and r["reason"] == "bad_response"
