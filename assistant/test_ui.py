"""Offline unit and security tests for the unified assistant Web UI (assistant/ui.py)."""

import sys

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from starlette.testclient import TestClient

import server as srv
import setups
import ui


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("AIGW_API_KEY", "sk-very-secret")
    built = []

    def fake_build_runner(setup, model, tools, meaning=None):
        by_name = {t.name: t for t in tools}

        class FakeRunner:
            def __init__(self):
                self.setup = setup
                self.seen_histories = []
                self.last_info = None

            async def answer(self, q, trace=None, history=None):
                self.seen_histories.append(list(history or []))
                if "both" in q.lower():
                    await by_name["now_list_partitions"].ainvoke({})
                    await by_name["past_list_known_series"].ainvoke({"name_contains": "lumi"})
                    reply = "Live IS up; archived lumiblock series available."
                else:
                    await by_name["past_list_known_series"].ainvoke({"name_contains": "lumi"})
                    reply = "An <b>answer</b>."
                self.last_info = setups.RunInfo(
                    setup=self.setup, route="both" if "both" in q.lower() else "past",
                    bound_tools=len(tools), calls=[], checks=[], ungrounded=[], zone_fixes=[])
                return reply

        r = FakeRunner()
        built.append((setup, r))
        return r

    monkeypatch.setattr(setups, "build_runner", fake_build_runner)
    monkeypatch.setattr(sys.modules["webis"], "list_partitions", lambda timeout=5.0: ["ATLAS", "initial"])
    monkeypatch.setattr(sys.modules["pbeast"], "health",
                        lambda: {"healthy": True, "servers": [{"name": "pbeast-1"}]})

    with TestClient(ui.make_app("m", default_setup="single", transport=srv.mcp),
                    base_url="http://127.0.0.1") as c:
        c.built = built
        yield c


def test_status_checks_both_live_is_and_pbeast(web):
    r = web.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["live_is"]["healthy"] is True and body["live_is"]["partitions"] == 2
    assert body["pbeast"]["healthy"] is True
    assert body["model"] == "m" and body["default_setup"] == "single"
    assert body["setups"] == ["single", "router", "multi"]


def test_status_returns_200_when_one_backend_up_and_503_when_both_down(web, monkeypatch):
    webis_mod = sys.modules["webis"]
    pbeast_mod = sys.modules["pbeast"]

    def webis_down(timeout=5.0):
        raise webis_mod.WebisError("unreachable", "connection refused", "http://127.0.0.1:8080/info/current")

    monkeypatch.setattr(webis_mod, "list_partitions", webis_down)
    r_half = web.get("/api/status")
    assert r_half.status_code == 200
    assert r_half.json()["live_is"]["healthy"] is False
    assert r_half.json()["pbeast"]["healthy"] is True

    def pbeast_down():
        raise pbeast_mod.PBeastError("unreachable", "no vpn")

    monkeypatch.setattr(pbeast_mod, "health", pbeast_down)
    r_down = web.get("/api/status")
    assert r_down.status_code == 503
    assert r_down.json()["live_is"]["healthy"] is False
    assert r_down.json()["pbeast"]["healthy"] is False


def test_ask_returns_tagged_live_and_archived_calls(web):
    r = web.post("/api/ask", json={"question": "Compare both live and past"}).json()
    assert r["sides"] == ["now", "past"]
    assert [(c["tool"], c["side"]) for c in r["calls"]] == [
        ("now_list_partitions", "now"),
        ("past_list_known_series", "past"),
    ]
    assert r["setup"] == "single" and r["warnings"] == [] and r["session_id"]


def test_setup_switcher_builds_and_caches_requested_setup(web):
    r1 = web.post("/api/ask", json={"question": "q", "setup": "router"}).json()
    assert r1["setup"] == "router"
    r2 = web.post("/api/ask", json={"question": "q", "setup": "C"}).json()
    assert r2["setup"] == "multi"
    assert [s for s, _ in web.built] == ["single", "router", "multi"]
    # Invalid setup returns 400
    assert web.post("/api/ask", json={"question": "q", "setup": "invalid"}).status_code == 400


def test_calls_do_not_leak_between_requests(web):
    for _ in range(2):
        assert len(web.post("/api/ask", json={"question": "q"}).json()["calls"]) == 1


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": 5}, {"question": "x" * 501}, []])
def test_bad_questions_rejected(web, body):
    assert web.post("/api/ask", json=body).status_code == 400


def test_csrf_content_type_body_cap_and_host_checks(web):
    assert web.post("/api/ask", content='{"question":"q"}',
                    headers={"content-type": "text/plain"}).status_code == 415
    assert web.post("/api/ask", json={"question": "q"},
                    headers={"origin": "https://evil.example"}).status_code == 403
    assert web.post("/api/ask", json={"question": "q"},
                    headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert web.post("/api/reset", json={"session_id": "abc"},
                    headers={"sec-fetch-site": "cross-site"}).status_code == 403
    huge = '{"question":"' + ("a" * (ui.MAX_BODY_BYTES + 100)) + '"}'
    assert web.post("/api/ask", content=huge,
                    headers={"content-type": "application/json"}).status_code == 413
    assert web.get("/", headers={"host": "evil.example"}).status_code == 400


def test_strict_csp_no_inline_js_and_secret_never_leaks(web):
    page = web.get("/")
    csp = page.headers["content-security-policy"]
    assert "unsafe-inline" not in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert "innerHTML" not in page.text
    js = web.get("/static/app.js").text
    assert "innerHTML" not in js and "textContent" in js
    css = web.get("/static/app.css").text
    assert "--acc-fg" in css and ".badge-now" in css and ".badge-past" in css
    for r in (page, web.get("/static/app.js"), web.post("/api/ask", json={"question": "q"})):
        assert "sk-very-secret" not in r.text


def test_failure_hides_internal_details_and_warnings_are_extracted(web, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("token sk-very-secret")

    runner = web.built[0][1]
    monkeypatch.setattr(runner, "answer", boom)
    err = web.post("/api/ask", json={"question": "q"})
    assert err.status_code == 500 and "secret" not in err.text

    async def flagged(*a, **k):
        return "ATLAS was RUNNING.\n\n[Check: this answer comes only from the P-BEAST archive]"

    monkeypatch.setattr(runner, "answer", flagged)
    ok = web.post("/api/ask", json={"question": "q"}).json()
    assert len(ok["warnings"]) == 1 and ok["warnings"][0].startswith("[Check:")


def test_multi_turn_session_carries_history_and_resets(web):
    r1 = web.post("/api/ask", json={"question": "First question"}).json()
    sid = r1["session_id"]
    r2 = web.post("/api/ask", json={"question": "Follow up", "session_id": sid}).json()
    assert r2["session_id"] == sid
    runner = web.built[0][1]
    assert len(runner.seen_histories[-1]) == 2
    assert web.post("/api/reset", json={"session_id": sid}).status_code == 200
    r3 = web.post("/api/ask", json={"question": "Fresh", "session_id": sid}).json()
    assert r3["session_id"] != sid
