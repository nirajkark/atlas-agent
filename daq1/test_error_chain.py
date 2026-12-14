"""Offline unit tests for DAQ-1 trace_error_chain (A2) and explain_tdaq_term (A8)."""

from datetime import datetime, timezone

import pytest

import server
import webis
from tdaq_common import provenance


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    t = datetime.strptime("2026-12-13T10:30:00Z", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    monkeypatch.setattr(server.clock, "now", lambda: t)


def _fn(tool_obj):
    return getattr(tool_obj, "fn", tool_obj)


def _obj(srv, name, attrs, updated="13/12/26 11:28:00.000000"):
    return {
        "name": f"{srv}.{name}", "type": "RCStateInfo", "updated": updated,
        "source": f"http://127.0.0.1:8080/info/current/ATLAS/is/{srv}/{srv}.{name}",
        "attributes": attrs, "descriptions": {},
    }


def test_trace_error_chain_walks_down_to_leaf_and_checks_pmg(monkeypatch):
    tree = {
        ("RunCtrl", "RootController"): _obj("RunCtrl", "RootController", {
            "state": "GTHSTOPPED", "fault": True,
            "badChildren": ["Calorimeters"],
            "errorReasons": ["Calorimeters: child in error (APPLICATION_ERROR)"],
        }),
        ("RunCtrl", "Calorimeters"): _obj("RunCtrl", "Calorimeters", {
            "state": "GTHSTOPPED", "fault": True,
            "badChildren": ["LDPBC_A2"],
            "errorReasons": ["LDPBC_A2: dead (APPLICATION_DEAD)"],
        }),
        ("RunCtrl", "LDPBC_A2"): _obj("RunCtrl", "LDPBC_A2", {
            "state": "NONE", "fault": True,
            "badChildren": [],
            "errorReasons": ["LDPBC_A2: input/output error (exit 11)"],
        }),
        ("PMG", "LDPBC_A2"): _obj("PMG", "LDPBC_A2", {
            "state": "exited", "host": "pc-lar-01", "exitCode": 11,
        }),
    }

    def fake_get(partition, srv, name, timeout=5.0):
        if (srv, name) not in tree:
            raise webis.WebisError("invalid_object", f"No such object: {srv}.{name}", "u")
        return tree[(srv, name)]

    monkeypatch.setattr(webis, "get_object", fake_get)
    r = _fn(server.trace_error_chain)("ATLAS")
    assert r["available"] is True and r["fault"] is True and r["stale"] is False
    assert r["nodes_visited"] == 3 and r["truncated"] is False
    assert [n["controller"] for n in r["chain"]] == ["RootController", "Calorimeters", "LDPBC_A2"]
    assert len(r["leaves"]) == 1
    assert r["leaves"][0]["controller"] == "LDPBC_A2"
    assert r["leaves"][0]["pmg"]["exit_code"] == 11
    assert "LDPBC_A2" in r["conclusion"]
    provenance.check(r)


def test_trace_error_chain_respects_max_nodes_cap(monkeypatch):
    def fake_get(partition, srv, name, timeout=5.0):
        if srv == "RunCtrl" and name == "RootController":
            return _obj("RunCtrl", "RootController", {
                "state": "RUNNING", "fault": True,
                "badChildren": [f"App_{i}" for i in range(100)],
                "errorReasons": [f"App_{i}: bad host (BAD_HOST)" for i in range(100)],
            })
        if srv == "RunCtrl":
            return _obj("RunCtrl", name, {"state": "RUNNING", "fault": True,
                                          "badChildren": [], "errorReasons": ["bad host"]})
        raise webis.WebisError("invalid_object", "no pmg", "u")

    monkeypatch.setattr(webis, "get_object", fake_get)
    r = _fn(server.trace_error_chain)("ATLAS", max_depth=3, max_nodes=5)
    assert r["available"] is True and r["truncated"] is True
    assert r["nodes_visited"] == 5
    provenance.check(r)


def test_trace_error_chain_flags_stale_root_controller(monkeypatch):
    monkeypatch.setattr(webis, "get_object", lambda p, s, n, timeout=5.0: _obj(
        "RunCtrl", "RootController", {"state": "RUNNING", "fault": False,
                                      "badChildren": [], "errorReasons": []},
        updated="23/11/26 21:07:58.000000"))
    r = _fn(server.trace_error_chain)("mytest")
    assert r["stale"] is True and "STALE" in r["conclusion"]


def test_trace_error_chain_rejects_bad_limits():
    r1 = _fn(server.trace_error_chain)("ATLAS", max_depth=0)
    r2 = _fn(server.trace_error_chain)("ATLAS", max_nodes=999)
    assert r1["available"] is False and r1["reason"] == "bad_limit"
    assert r2["available"] is False and r2["reason"] == "bad_limit"


def test_explain_tdaq_term_tool():
    r = _fn(server.explain_tdaq_term)("busy")
    assert r["available"] is True and r["term"] == "busy"
    assert "run_control" in r["meanings"] and "ctp" in r["meanings"]
    provenance.check(r)
