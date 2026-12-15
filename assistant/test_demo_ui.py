"""Offline unit and security tests for the Supervisor Demo Console (assistant/demo_ui.py)."""

import sys

import pytest
from starlette.testclient import TestClient

import demo_catalog
import demo_ui
import server as srv
import setups


@pytest.fixture
def demo_web(monkeypatch):
    monkeypatch.setenv("AIGW_API_KEY", "sk-very-secret")
    built = []

    def fake_build_runner(setup, model, tools, meaning=None):
        by_name = {t.name: t for t in tools}
        is_on = True if meaning is None else bool(meaning)

        class FakeRunner:
            def __init__(self):
                self.setup = setup
                self.meaning = is_on
                self.seen_histories = []
                self.last_info = None

            async def answer(self, q, trace=None, history=None):
                self.seen_histories.append(list(history or []))
                if self.meaning:
                    await by_name["past_get_taking_data_at"].ainvoke(
                        {"partition": "ATLAS", "time": "2025-06-02T02:17", "timezone": "CERN"}
                    )
                    reply = "No — RUNNING but L1 rate was 0 Hz (not taking data)."
                    bound = 44
                else:
                    await by_name["past_list_known_series"].ainvoke({"name_contains": "lumi"})
                    reply = "Yes — ATLAS was RUNNING."
                    bound = 35
                self.last_info = setups.RunInfo(
                    setup=self.setup, route="past", bound_tools=bound,
                    calls=[], checks=[], ungrounded=[], zone_fixes=[])
                return reply

        r = FakeRunner()
        built.append((is_on, setup, r))
        return r

    monkeypatch.setattr(setups, "build_runner", fake_build_runner)
    monkeypatch.setattr(sys.modules["webis"], "list_partitions", lambda timeout=5.0: ["ATLAS", "initial"])
    monkeypatch.setattr(sys.modules["pbeast"], "health",
                        lambda: {"healthy": True, "servers": [{"name": "pbeast-1"}]})
    monkeypatch.setattr(sys.modules["pbeast"], "read_series", lambda *a, **k: [])

    app = demo_ui.make_app("gpt-oss-20b", default_setup="single",
                           transport_on=srv.mcp, transport_off=srv.mcp)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.built = built
        yield c


def test_demo_catalog_has_all_chapters_cases_scoreboard_and_no_discussion_questions(demo_web):
    r = demo_web.get("/api/demo-catalog")
    assert r.status_code == 200
    body = r.json()
    assert len(body["chapters"]) == 6
    assert len(body["cases"]) >= 20
    assert len(body["scoreboard"]) >= 5
    assert len(body["failures"]) >= 6
    assert len(body["recorded_comparisons"]) >= 7
    assert "supervisor_questions" not in body
    # Every Chapter 2 case recommends side-by-side compare
    meaning_cases = [c for c in body["cases"] if c["chapter"] == "meaning"]
    assert len(meaning_cases) >= 5 and all(c["recommended_mode"] == "compare" for c in meaning_cases)


def test_status_reports_dual_backends_and_tool_counts(demo_web):
    r = demo_web.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["live_is"]["healthy"] is True and body["live_is"]["partitions"] == 2
    assert body["pbeast"]["healthy"] is True
    assert body["model"] == "gpt-oss-20b"
    assert body["tools_on"] == 44 and body["meaning_tool_count"] == 9


def test_ask_supports_meaning_on_and_off_and_rejects_bad_meaning(demo_web):
    r_on = demo_web.post("/api/ask", json={"question": "q", "meaning": "on"})
    assert r_on.status_code == 200
    d_on = r_on.json()
    assert d_on["meaning"] == "on" and d_on["bound_tools"] == 44
    assert d_on["meaning_tools_used"] == ["past_get_taking_data_at"]

    r_off = demo_web.post("/api/ask", json={"question": "q", "meaning": "off"})
    assert r_off.status_code == 200
    d_off = r_off.json()
    assert d_off["meaning"] == "off" and d_off["bound_tools"] == 35
    assert d_off["meaning_tools_used"] == []

    assert demo_web.post("/api/ask", json={"question": "q", "meaning": "maybe"}).status_code == 400


def test_compare_runs_on_and_off_in_parallel_without_call_cross_contamination(demo_web):
    r = demo_web.post("/api/compare", json={
        "question": "Was ATLAS taking data at 02:17 CERN time on 2 June 2025?",
        "setup": "router",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["setup"] == "router"
    assert body["off"]["meaning"] == "off" and body["on"]["meaning"] == "on"
    assert [c["tool"] for c in body["off"]["calls"]] == ["past_list_known_series"]
    assert [c["tool"] for c in body["on"]["calls"]] == ["past_get_taking_data_at"]
    assert body["diff"]["meaning_tools_used"] == ["past_get_taking_data_at"]
    assert body["diff"]["bound_delta"] == 9


def test_security_headers_csp_csrf_body_cap_and_no_inline_or_secret_leak(demo_web):
    page = demo_web.get("/")
    assert page.status_code == 200
    csp = page.headers["content-security-policy"]
    assert "unsafe-inline" not in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert "innerHTML" not in page.text
    # No live model switcher or discussion questions tab
    assert "Discussion" not in page.text

    js = demo_web.get("/static/demo.js").text
    assert "innerHTML" not in js and "textContent" in js
    css = demo_web.get("/static/demo.css").text
    assert "--acc-fg" in css and ".ab-grid" in css
    assert "prefers-color-scheme: dark" not in css

    # CSRF & content-type & body-size protections on /api/compare and /api/ask
    assert demo_web.post("/api/compare", json={"question": "q"},
                         headers={"origin": "https://evil.example"}).status_code == 403
    assert demo_web.post("/api/compare", json={"question": "q"},
                         headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert demo_web.post("/api/compare", content='{"question":"q"}',
                         headers={"content-type": "text/plain"}).status_code == 415
    huge = '{"question":"' + ("a" * (demo_ui.MAX_BODY_BYTES + 100)) + '"}'
    assert demo_web.post("/api/compare", content=huge,
                         headers={"content-type": "application/json"}).status_code == 413
    assert demo_web.get("/", headers={"host": "evil.example"}).status_code == 400

    for resp in (page, demo_web.get("/static/demo.js"), demo_web.get("/api/demo-catalog"),
                 demo_web.post("/api/compare", json={"question": "q"})):
        assert "sk-very-secret" not in resp.text


def test_compare_hides_internal_exception_details(demo_web, monkeypatch):
    # Ensure both runners exist first, then break one
    demo_web.post("/api/compare", json={"question": "warmup"})
    async def boom(*a, **k):
        raise RuntimeError("leaked sk-very-secret")
    monkeypatch.setattr(demo_web.built[0][2], "answer", boom)
    r = demo_web.post("/api/compare", json={"question": "q"})
    assert r.status_code == 500 and "secret" not in r.text


def test_real_dual_mcp_subprocesses_expose_44_on_and_35_off(monkeypatch):
    """End-to-end verification that demo_ui spawns true TDAQ_MEANING=on (44) and off (35) servers."""
    seen_tools = {}

    def capture_runner(setup, model, tools, meaning=None):
        seen_tools[bool(meaning)] = {t.name for t in tools}

        class DummyRunner:
            last_info = None
            async def answer(self, q, trace=None, history=None):
                return "ok"

        return DummyRunner()

    monkeypatch.setattr(setups, "build_runner", capture_runner)
    with TestClient(demo_ui.make_app("gpt-oss-20b"), base_url="http://127.0.0.1") as c:
        r = c.post("/api/compare", json={"question": "Was ATLAS taking data?"})
        assert r.status_code == 200
    assert len(seen_tools[True]) == 44 and "past_get_incident_timeline" in seen_tools[True]
    assert len(seen_tools[False]) == 35 and "past_get_incident_timeline" not in seen_tools[False]
    assert len(seen_tools[True] - seen_tools[False]) == 9
