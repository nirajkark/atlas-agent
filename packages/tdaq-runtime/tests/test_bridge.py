"""Tests for `tdaq_runtime.agent.bridge`: MCP-to-LangChain wrapping and tool prefixing."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from tdaq_runtime.agent import bridge


class FakeClient:
    def __init__(self, tools, results):
        self._tools = tools
        self._results = results
        self.calls = []

    async def list_tools(self):
        return self._tools

    async def call_tool(self, name, args, raise_on_error=False):
        self.calls.append((name, args, raise_on_error))
        return self._results[name]


def _tool_def(name: str, description: str | None = "desc", schema: dict | None = None):
    return SimpleNamespace(
        name=name,
        description=description,
        input_schema=schema
        or {
            "type": "object",
            "properties": {"partition": {"type": "string"}},
            "required": ["partition"],
        },
    )


def test_mcp_tools_wraps_metadata_and_strips_debug_queries(capsys):
    raw_structured = {
        "available": True,
        "state": "RUNNING",
        "_debug_queries": [
            {"service": "webis", "url": "http://127.0.0.1:8080/info/current/ATLAS?format=json"},
            {"service": "pbeast", "url": "https://pbeast/tdaq/pbeast/readSeries?id=ATLAS"},
        ],
    }
    client = FakeClient(
        [_tool_def("get_run_state", "Read current state")],
        {
            "get_run_state": SimpleNamespace(
                is_error=False, structured_content=raw_structured, content=[]
            )
        },
    )
    recorded = []

    async def go():
        tools = await bridge.mcp_tools(
            client, verbose=True, record=lambda n, a, d: recorded.append((n, a, d))
        )
        assert len(tools) == 1
        t = tools[0]
        assert t.name == "get_run_state"
        assert t.description == "Read current state"
        assert t.args_schema["required"] == ["partition"]
        return await t.coroutine(partition="ATLAS")

    raw_json = asyncio.run(go())
    parsed = json.loads(raw_json)
    assert parsed == {"available": True, "state": "RUNNING"}
    assert "_debug_queries" not in parsed
    assert "_debug_queries" in raw_structured

    assert recorded == [
        ("get_run_state", {"partition": "ATLAS"}, {"available": True, "state": "RUNNING"})
    ]
    assert client.calls == [("get_run_state", {"partition": "ATLAS"}, False)]

    out = capsys.readouterr().out
    assert "[tool] get_run_state({'partition': 'ATLAS'})" in out
    assert "[webis] GET http://127.0.0.1:8080/info/current/ATLAS?format=json" in out
    assert "[pbeast] GET https://pbeast/tdaq/pbeast/readSeries?id=ATLAS" in out
    assert "[tool] get_run_state answered in " in out


def test_mcp_tools_handles_is_error_and_unstructured_fallback():
    client = FakeClient(
        [
            _tool_def("broken_tool", None),
            _tool_def("plain_tool", "plain text"),
        ],
        {
            "broken_tool": SimpleNamespace(is_error=True, structured_content=None, content="boom"),
            "plain_tool": SimpleNamespace(
                is_error=False, structured_content=None, content="hello raw"
            ),
        },
    )
    recorded = []

    async def go():
        tools = await bridge.mcp_tools(
            client, verbose=False, record=lambda n, a, d: recorded.append((n, a, d))
        )
        by_name = {t.name: t for t in tools}
        assert by_name["broken_tool"].description == ""
        err_out = json.loads(await by_name["broken_tool"].coroutine(partition="ATLAS"))
        raw_out = json.loads(await by_name["plain_tool"].coroutine(partition="ATLAS"))
        return err_out, raw_out

    err_out, raw_out = asyncio.run(go())
    assert err_out == {"available": False, "reason": "tool_error", "detail": "boom"}
    assert raw_out == {"content": "hello raw"}
    assert recorded == [
        (
            "broken_tool",
            {"partition": "ATLAS"},
            {"available": False, "reason": "tool_error", "detail": "boom"},
        ),
        ("plain_tool", {"partition": "ATLAS"}, {"content": "hello raw"}),
    ]


def test_mcp_tools_applies_optional_tool_prefix_while_calling_raw_mcp_name():
    client = FakeClient(
        [_tool_def("get_run_state", "Read current state")],
        {
            "get_run_state": SimpleNamespace(
                is_error=False, structured_content={"available": True, "state": "RUNNING"}, content=[]
            )
        },
    )
    recorded = []

    async def go():
        tools = await bridge.mcp_tools(
            client,
            verbose=False,
            record=lambda n, a, d: recorded.append((n, a, d)),
            tool_prefix="is_live",
        )
        assert [t.name for t in tools] == ["is_live__get_run_state"]
        return json.loads(await tools[0].coroutine(partition="ATLAS"))

    res = asyncio.run(go())
    assert res == {"available": True, "state": "RUNNING"}
    assert client.calls == [("get_run_state", {"partition": "ATLAS"}, False)]
    assert recorded == [
        ("is_live__get_run_state", {"partition": "ATLAS"}, {"available": True, "state": "RUNNING"})
    ]
