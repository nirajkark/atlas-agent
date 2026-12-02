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

        async def ainvoke(self, st):
            await self.tools["list_known_series"].ainvoke({"name_contains": "lumi"})
            return {"messages": [HumanMessage("q"), ToolMessage(content="{}", tool_call_id="1"),
                                 AIMessage("An <b>answer</b>.")]}
    monkeypatch.setattr(agent, "build", lambda model, tools: Graph(tools))
    with TestClient(ui.make_app("m", transport=srv.mcp), base_url="http://127.0.0.1") as c:
        yield c


def test_answer_comes_with_its_evidence(web):
    r = web.post("/api/ask", json={"question": "q"}).json()
    assert r["answer"] == "An <b>answer</b>." and r["calls"][0]["tool"] == "list_known_series"
    assert "lumiblock" in r["calls"][0]["result"]["series"]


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


def test_foreign_host_names_are_refused(web):
    assert web.get("/", headers={"host": "evil.example"}).status_code == 400


def test_key_never_reaches_the_page(web):
    for r in (web.get("/"), web.post("/api/ask", json={"question": "q"})):
        assert "sk-very-secret" not in r.text


def test_failure_is_shown_without_details(web, monkeypatch):
    async def boom(*a):
        raise RuntimeError("token sk-very-secret")
    monkeypatch.setattr(agent, "answer", boom)
    r = web.post("/api/ask", json={"question": "q"})
    assert r.status_code == 500 and "secret" not in r.text


def test_page_inserts_text_not_html(web):
    page = web.get("/").text
    assert "innerHTML" not in page and "textContent" in page
