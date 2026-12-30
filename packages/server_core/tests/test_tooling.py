"""Tests for `tdaq_server_core.tooling`: read-only enforcement, caps, envelope check, and purity."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest
from pydantic import ValidationError

from tdaq_contracts import READ_ONLY_ANNOTATIONS, EffectClass
from tdaq_server_core import execution, tooling


class Boom(Exception):
    pass


class FakeMCP:
    """Minimal duck-typed MCP registry for pure core tests without importing `fastmcp`."""

    def __init__(self) -> None:
        self.registered: list[tuple[object, dict, dict]] = []

    def tool(self, *, annotations=None, meta=None):
        def decorator(fn):
            self.registered.append((fn, dict(annotations or {}), dict(meta or {})))
            return fn

        return decorator


def test_importing_core_leaves_heavy_dependencies_out_of_sys_modules():
    """Importing `tdaq_server_core` must not pull in guardrails, agent, LLM SDKs, fastmcp, or readline."""
    code = (
        "import sys\n"
        "import tdaq_server_core\n"
        "from tdaq_server_core import (\n"
        "    config, execution, formatting, normalization, sanitization, "
        "server_cli, tooling, topology, validation\n"
        ")\n"
        "forbidden = ('tdaq_guardrails', 'tdaq_agent', 'fastmcp', 'langchain', 'langchain_core', "
        "'langchain_openai', 'langgraph', 'openai', 'readline')\n"
        "loaded = [m for m in forbidden if m in sys.modules]\n"
        "assert not loaded, f'Unexpected modules imported: {loaded}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


@pytest.mark.parametrize("bad_effect", [EffectClass.SUBSCRIBE, EffectClass.MUTATE])
def test_read_only_tool_rejects_subscribe_and_mutate_at_registration_time(bad_effect):
    mcp = FakeMCP()
    tool = tooling.read_only_tool(
        mcp,
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    with pytest.raises(ValueError, match="not permitted in read-only builds"):
        @tool(effect=bad_effect)
        def forbidden_tool() -> dict:
            return {"available": True}

    assert mcp.registered == []

    with pytest.raises(ValueError, match="not permitted in read-only builds"):
        tooling.read_only_tool(
            mcp,
            Boom,
            lambda e: {"available": False, "reason": str(e)},
            default_effect=bad_effect,
        )


def test_read_only_tool_registers_with_read_only_annotations_and_effects():
    mcp = FakeMCP()
    tool = tooling.read_only_tool(
        mcp,
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    def light_read() -> dict:
        return {"available": True, "value": 1}

    @tool(effect=EffectClass.READ_HEAVY)
    def heavy_read() -> dict:
        return {"available": True, "value": 2}

    assert light_read._tdaq_effect is EffectClass.READ
    assert heavy_read._tdaq_effect is EffectClass.READ_HEAVY
    assert len(mcp.registered) == 2
    for _, ann, _ in mcp.registered:
        assert ann == READ_ONLY_ANNOTATIONS
    assert mcp.registered[0][2] == {"tdaq_effect": "read"}
    assert mcp.registered[1][2] == {"tdaq_effect": "read-heavy"}
    assert light_read() == {"available": True, "value": 1}
    assert heavy_read() == {"available": True, "value": 2}


def test_read_only_tool_registers_cleanly_on_real_fastmcp():
    from fastmcp import Client, FastMCP

    mcp = FastMCP("tdaq-test")
    tool = tooling.read_only_tool(
        mcp,
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    def light_ping() -> dict:
        return {"available": True, "ok": True}

    @tool(effect=EffectClass.READ_HEAVY)
    async def heavy_ping() -> dict:
        return {"available": True, "ok": True}

    assert light_ping() == {"available": True, "ok": True}
    assert asyncio.run(heavy_ping()) == {"available": True, "ok": True}

    async def inspect_wire_meta() -> dict[str, dict | None]:
        async with Client(mcp) as client:
            tools = await client.list_tools()
            return {t.name: t.meta for t in tools}

    wire_meta = asyncio.run(inspect_wire_meta())
    assert wire_meta["light_ping"] is not None
    assert wire_meta["light_ping"]["tdaq_effect"] == "read"
    assert wire_meta["heavy_ping"] is not None
    assert wire_meta["heavy_ping"]["tdaq_effect"] == "read-heavy"


def test_read_only_tool_validates_envelope_with_tdaq_contracts():
    mcp = FakeMCP()
    tool = tooling.read_only_tool(
        mcp,
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    def bad_envelope() -> dict:
        return {"available": False}  # missing required non-empty reason

    with pytest.raises(ValidationError):
        bad_envelope()


def test_cut_long_text_and_lists():
    r = tooling.cut({"msg": "x" * 1000, "xs": list(range(300)), "n": 5})
    assert r["msg"].endswith("[cut, 1000 characters]") and len(r["msg"]) < 700
    assert len(r["xs"]) == tooling.MAX_ITEMS + 1 and r["n"] == 5


def test_tool_errors_become_unavailable_and_calls_are_logged(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("TDAQ_SERVER_LOG", str(log))
    tool = tooling.read_only_tool(
        FakeMCP(),
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    def f(x: int) -> dict:
        raise Boom("no_data")

    assert f(x=1) == {"available": False, "reason": "no_data"}
    line = json.loads(log.read_text())
    assert line["tool"] == "f" and line["reason"] == "no_data" and line["args"] == {"x": 1}


def test_cut_caps_dict_keys_preserves_list_dict_type_and_supports_async():
    big_dict = {f"k{i}": i for i in range(150)}
    out = tooling.cut(big_dict)
    assert out["_truncated_keys"] == 50 and len(out) == tooling.MAX_KEYS + 1

    dict_list = [{"id": i} for i in range(205)]
    out_list = tooling.cut(dict_list)
    assert len(out_list) == tooling.MAX_ITEMS + 1 and isinstance(out_list[-1], dict)

    tool = tooling.read_only_tool(
        FakeMCP(),
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    async def af(x: int) -> dict:
        return {"available": True, "x": x}

    assert asyncio.run(af(x=7)) == {"available": True, "x": 7}


def test_parallel_map_preserves_order_and_records_worker_debug_queries():
    tool = tooling.read_only_tool(
        FakeMCP(),
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    def fetch_many() -> dict:
        out = tooling.parallel_map(
            ["c", "a", "b"],
            lambda k: (
                tooling.record_query("webis", f"http://webis/{k}"),
                k.upper(),
            )[1],
        )
        return {"available": True, "order": list(out.keys()), "values": out}

    res = fetch_many()
    assert res["order"] == ["c", "a", "b"]
    assert res["values"] == {"c": "C", "a": "A", "b": "B"}
    urls = sorted(q["url"] for q in res["_debug_queries"])
    assert urls == ["http://webis/a", "http://webis/b", "http://webis/c"]
    assert tooling.query_buffer() is None
    assert execution.parallel_map is tooling.parallel_map
    assert execution.record_query is tooling.record_query


def test_enforce_byte_cap_truncates_cleanly_without_dead_conclusion_key():
    huge = {"available": True, "reason": "ok", "source": "http://x", "payload": {"k": "x" * 1000}}
    capped = tooling._enforce_byte_cap(huge, max_bytes=50)
    assert "conclusion" not in capped
    assert capped["available"] is True and capped["source"] == "http://x"
    assert capped["_truncated_bytes"] > 50

    unavail = {"available": False, "payload": {"k": "x" * 1000}}
    capped_unavail = tooling._enforce_byte_cap(unavail, max_bytes=50)
    assert capped_unavail["available"] is False and capped_unavail["reason"] == "truncated"


def test_finish_sanitizes_response_args_and_debug_queries_before_cap_and_log(tmp_path, monkeypatch):
    log = tmp_path / "server.jsonl"
    monkeypatch.setenv("TDAQ_SERVER_LOG", str(log))
    tool = tooling.read_only_tool(
        FakeMCP(),
        Boom,
        lambda e: {"available": False, "reason": str(e)},
    )

    @tool
    def leaky_tool(partition: str, api_key: str = "", url: str = "") -> dict:
        tooling.record_query("webis", "https://alice:topsecret@webis.cern.ch/info/ATLAS?token=qtok")
        return {
            "available": True,
            "partition": partition,
            "environment": {"AIGW_API_KEY": "sk-1234567890abcdefghij123456"},
            "detail": "ok\u202e\U000e0041 Bearer secret_bearer_999 " + ("x" * 700),
            "cmdline": "daq_app -p ATLAS --password supersecret",
        }

    res = leaky_tool("ATLAS", api_key="caller-secret", url="https://bob:pw@host.cern.ch/path")

    # Response redacted BEFORE cut() / byte cap, and Unicode stripped.
    assert res["environment"] == "[REDACTED: sensitive field]"
    assert "sk-1234567890abcdefghij123456" not in json.dumps(res)
    assert "secret_bearer_999" not in res["detail"]
    assert "\u202e" not in res["detail"] and "\U000e0041" not in res["detail"]
    assert res["detail"].startswith("ok Bearer [REDACTED] ")
    assert res["detail"].endswith("characters]")
    assert res["cmdline"] == "daq_app -p ATLAS --password [REDACTED]"

    # Debug queries have URL userinfo and query secrets stripped.
    assert res["_debug_queries"] == [
        {"service": "webis", "url": "https://webis.cern.ch/info/ATLAS?token=[REDACTED]"}
    ]

    # Server log has caller args sanitized too.
    logged = json.loads(log.read_text())
    assert logged["tool"] == "leaky_tool"
    assert logged["args"]["api_key"] == "[REDACTED: sensitive field]"
    assert logged["args"]["url"] == "https://host.cern.ch/path"
    assert "caller-secret" not in log.read_text()
    assert "bob:pw" not in log.read_text()
