"""Reply contract (UPG-05): every tool, whatever Webis does, returns a dict with the shared
provenance fields (tdaq_common.provenance), never a raw exception.

servers.read_only_tool only validates replies that carry `available`, so this test also
requires the key: a reply without it would skip the check silently.
"""

import asyncio

import httpx
import pytest
from fastmcp import Client

import server
import webis
from tdaq_common import provenance

ARGS = dict(partition="ATLAS", server="RunCtrl", object_name="RunCtrl.RootController")
OBJECT = ["RunCtrl.RootController", "RCStateInfo", "20/11/26 10:42:47.605131",
          {"name": "state", "value": "RUNNING"}, {"name": "fault", "value": False},
          {"name": "busy", "value": False}, {"name": "errorReasons", "value": []},
          {"name": "badChildren", "value": []}]


def _reply(kind):
    def handler(request):
        if kind == "down":
            raise httpx.ConnectError("connection refused")
        if kind == "busy":
            return httpx.Response(503, text="busy")
        if kind == "missing":
            return httpx.Response(404, json={"error": "invalid_object",
                                             "error_description": "No such object"})
        if kind == "odd_json":
            return httpx.Response(200, json={"unexpected": 1})
        return httpx.Response(200, json=OBJECT)     # an object, also where a list is expected
    return handler


def _call_every_tool():
    async def go():
        async with Client(server.mcp) as c:
            out = {}
            for t in await c.list_tools():
                args = {k: ARGS[k] for k in t.input_schema.get("required", [])}
                r = await c.call_tool(t.name, args, raise_on_error=False)
                out[t.name] = (r.is_error, r.content if r.is_error else r.data)
            return out
    return asyncio.run(go())


@pytest.mark.parametrize("kind", ["down", "busy", "missing", "odd_json", "object"])
def test_every_tool_reply_has_the_shared_provenance_fields(monkeypatch, kind):
    monkeypatch.setattr(webis, "_shared_client",
                        lambda: httpx.Client(transport=httpx.MockTransport(_reply(kind))))
    replies = _call_every_tool()
    assert len(replies) == 14
    for name, (is_error, r) in replies.items():
        assert not is_error, f"{name} raised instead of replying: {r}"
        assert isinstance(r, dict) and "available" in r, f"{name}: {r!r:.200}"
        provenance.check(r)


def test_listings_of_the_wrong_shape_are_bad_responses(monkeypatch):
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
