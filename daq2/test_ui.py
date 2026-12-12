import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from starlette.testclient import TestClient

import agent
import server as srv
import ui


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("AIGW_API_KEY", "sk-very-secret")

    class Graph:
        def __init__(self, tools):
            self.tools = {t.name: t for t in tools}
            self.seen_messages = []

        async def ainvoke(self, st):
            self.seen_messages.append(st["messages"])
            await self.tools["list_known_series"].ainvoke({"name_contains": "lumi"})
            return {"messages": [HumanMessage("q"), ToolMessage(content="{}", tool_call_id="1"),
                                 AIMessage("An <b>answer</b>.")]}
    graphs = []
    monkeypatch.setattr(agent, "build", lambda model, tools: graphs.append(Graph(tools)) or graphs[-1])
    with TestClient(ui.make_app("m", transport=srv.mcp), base_url="http://127.0.0.1") as c:
        c.graphs = graphs
        yield c


def test_answer_comes_with_its_evidence(web):
    r = web.post("/api/ask", json={"question": "q"}).json()
    assert r["answer"] == "An <b>answer</b>." and r["calls"][0]["tool"] == "list_known_series"
    assert "lumiblock" in r["calls"][0]["result"]["series"]
    assert r["warnings"] == [] and r["session_id"]


def test_calls_do_not_leak_into_the_next_question(web):
    for _ in range(2):
        assert len(web.post("/api/ask", json={"question": "q"}).json()["calls"]) == 1


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": 5}, {"question": "x" * 501}, []])
def test_bad_questions(web, body):
    assert web.post("/api/ask", json=body).status_code == 400


def test_other_websites_cannot_ask(web):
    # a cross-site form can only send these content types
    assert web.post("/api/ask", content='{"question":"q"}',
                    headers={"content-type": "text/plain"}).status_code == 415
    # cross-origin / cross-site browser requests are rejected with 403
    assert web.post("/api/ask", json={"question": "q"},
                    headers={"origin": "https://evil.example"}).status_code == 403
    assert web.post("/api/ask", json={"question": "q"},
                    headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_case_insensitive_content_type_and_body_size_cap(web):
    r = web.post("/api/ask", content='{"question":"q"}',
                 headers={"content-type": "Application/JSON ; charset=utf-8"})
    assert r.status_code == 200
    huge = '{"question":"' + ("a" * (ui.MAX_BODY_BYTES + 100)) + '"}'
    assert web.post("/api/ask", content=huge,
                    headers={"content-type": "application/json"}).status_code == 413


def test_foreign_host_names_are_refused(web):
    assert web.get("/", headers={"host": "evil.example"}).status_code == 400


def test_key_never_reaches_the_page(web):
    for r in (web.get("/"), web.get("/static/app.js"), web.post("/api/ask", json={"question": "q"})):
        assert "sk-very-secret" not in r.text


def test_failure_is_shown_without_details(web, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("token sk-very-secret")
    monkeypatch.setattr(agent, "answer", boom)
    r = web.post("/api/ask", json={"question": "q"})
    assert r.status_code == 500 and "secret" not in r.text


def test_page_inserts_text_not_html_and_strict_csp(web):
    page = web.get("/")
    csp = page.headers["content-security-policy"]
    assert "unsafe-inline" not in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert "innerHTML" not in page.text
    js = web.get("/static/app.js").text
    assert "innerHTML" not in js and "textContent" in js
    css = web.get("/static/app.css").text
    assert "--acc-fg" in css


def test_structured_warnings_extract_trailing_check_banner(web, monkeypatch):
    async def flagged(*a, **k):
        return "ATLAS was RUNNING.\n\n[Check: not found in the tool results, verify before use: 9999]"
    monkeypatch.setattr(agent, "answer", flagged)
    r = web.post("/api/ask", json={"question": "q"}).json()
    assert len(r["warnings"]) == 1 and r["warnings"][0].startswith("[Check:")


def test_multi_turn_session_carries_history_and_resets(web):
    r1 = web.post("/api/ask", json={"question": "Was ATLAS running at 08:00?"}).json()
    sid = r1["session_id"]
    r2 = web.post("/api/ask", json={"question": "CERN time", "session_id": sid}).json()
    assert r2["session_id"] == sid
    # Second invocation received prior user + assistant turn in history
    assert len(web.graphs[0].seen_messages[-1]) == 3
    assert web.post("/api/reset", json={"session_id": sid}).status_code == 200
    r3 = web.post("/api/ask", json={"question": "Fresh", "session_id": sid}).json()
    assert r3["session_id"] != sid
