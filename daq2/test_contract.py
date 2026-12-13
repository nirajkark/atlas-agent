"""Reply contract (UPG-05): every tool, whatever P-BEAST does, returns a dict with the shared
provenance fields (tdaq_common.provenance), never a raw exception.

servers.read_only_tool only validates replies that carry `available`, so this test also
requires the key: a reply without it would skip the check silently.
"""

import asyncio

import httpx
import pytest
from fastmcp import Client

import pbeast
import server as srv
from tdaq_common import provenance

MS = 1760941800000         # 2025-10-20 08:30:00 CEST
ARGS = dict(partition="ATLAS", time="2025-10-20T08:30", start="2025-10-20T08:00",
            end="2025-10-20T09:00", is_class="RCStateInfo", attribute="state",
            object_name="RunCtrl.RootController", name="lumiblock", counter="l1_triggers",
            rate="l1_rate")


def _reply(kind):
    def handler(request):
        if kind == "down":
            raise httpx.ConnectError("connection refused")
        if kind == "busy":
            return httpx.Response(503, text="busy")
        if kind == "empty":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[{"name": "x", "isString": False,
                                          "datapoints": [[MS - 600_000, 5], [MS, 5]]}])
    return handler


def _call_every_tool():
    async def go():
        async with Client(srv.mcp) as c:
            out = {}
            for t in await c.list_tools():
                props = t.input_schema.get("properties", {})
                args = {k: ARGS[k] for k in t.input_schema.get("required", [])}
                if "timezone" in props:
                    args["timezone"] = "CERN"
                r = await c.call_tool(t.name, args, raise_on_error=False)
                out[t.name] = (r.is_error, r.content if r.is_error else r.data)
            return out
    return asyncio.run(go())


@pytest.mark.parametrize("kind", ["down", "busy", "empty", "data"])
def test_every_tool_reply_has_the_shared_provenance_fields(monkeypatch, kind):
    monkeypatch.delenv("PBEAST_REPLAY", raising=False)
    monkeypatch.delenv("PBEAST_URL", raising=False)
    monkeypatch.setattr(pbeast, "_client",
                        lambda: httpx.Client(transport=httpx.MockTransport(_reply(kind))))
    replies = _call_every_tool()
    assert len(replies) == 28
    for name, (is_error, r) in replies.items():
        assert not is_error, f"{name} raised instead of replying: {r}"
        assert isinstance(r, dict) and "available" in r, f"{name}: {r!r:.200}"
        provenance.check(r)
        if r["available"] is False and kind in ("down", "busy"):
            assert r.get("reason") or any(isinstance(v, dict) and v.get("reason")
                                          for v in r.values()), f"{name}: no reason given"
