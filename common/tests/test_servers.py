import json

from fastmcp import FastMCP

from tdaq_common import servers


class Boom(Exception):
    pass


def test_cut_long_text_and_lists():
    r = servers.cut({"msg": "x" * 1000, "xs": list(range(300)), "n": 5})
    assert r["msg"].endswith("[cut, 1000 characters]") and len(r["msg"]) < 700
    assert len(r["xs"]) == servers.MAX_ITEMS + 1 and r["n"] == 5


def test_tool_errors_become_unavailable_and_calls_are_logged(tmp_path, monkeypatch):
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("TDAQ_SERVER_LOG", str(log))
    tool = servers.read_only_tool(FastMCP("t"), Boom, lambda e: {"available": False,
                                                               "reason": str(e)})

    @tool
    def f(x: int) -> dict:
        raise Boom("no_data")

    assert f(x=1) == {"available": False, "reason": "no_data"}
    line = json.loads(log.read_text())
    assert line["tool"] == "f" and line["reason"] == "no_data" and line["args"] == {"x": 1}
