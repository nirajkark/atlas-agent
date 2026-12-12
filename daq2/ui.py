"""Local web page for asking the agent questions.

    uv run python ui.py              # http://127.0.0.1:8765
Listens on this computer only. The LLM key stays in this process; the page never sees it.
"""

import argparse
import asyncio
from collections import OrderedDict
import contextlib
import contextvars
import json
import os
import secrets
import time
from urllib.parse import urlparse

import uvicorn
from fastmcp import Client
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

import agent

MAX_QUESTION = 500
MAX_BODY_BYTES = 32 * 1024
MAX_CONCURRENT = 4
MAX_SESSIONS = 50
MAX_HISTORY_TURNS = 6
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})

_SEC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
_PAGE_CSP = (
    "default-src 'none'; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
_WARNING_PREFIXES = ("[Check:", "[Unverified:", "[Note:", "[No answer:")

_REQ_CALLS: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar(
    "ui_req_calls", default=None
)


def _extract_warnings(reply: str) -> list[str]:
    """Extract structured guardrail banners ([Check:...], [Unverified:...], etc.) from reply."""
    return [line.strip() for line in reply.splitlines() if line.strip().startswith(_WARNING_PREFIXES)]


def _is_cross_site(request) -> bool:
    """Reject cross-site browser POSTs to localhost (ISS-023 CSRF defense)."""
    sfs = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sfs and sfs not in ("same-origin", "none"):
        return True
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        try:
            parsed = urlparse(origin)
        except ValueError:
            return True
        if parsed.scheme not in ("http", "https") or parsed.hostname not in _LOCAL_HOSTS:
            return True
    return False


def make_app(model: str, transport=None) -> Starlette:
    sem = asyncio.Semaphore(MAX_CONCURRENT)
    reconnect_lock = asyncio.Lock()
    state: dict = {"stack": None}
    sessions: OrderedDict[str, list[dict]] = OrderedDict()

    def _record_call(n, a, r):
        bucket = _REQ_CALLS.get()
        if bucket is not None:
            bucket.append({"tool": n, "args": a, "result": r})

    async def _connect():
        stack = contextlib.AsyncExitStack()
        client = await stack.enter_async_context(Client(transport or agent.server_transport()))
        tools = await agent.mcp_tools(client, False, _record_call)
        state.update(stack=stack, client=client, graph=agent.build(model, tools))

    async def _ensure_connected():
        async with reconnect_lock:
            c = state.get("client")
            if c is not None and getattr(c, "is_connected", lambda: True)():
                return
            old = state.get("stack")
            if old is not None:
                with contextlib.suppress(Exception):
                    await old.aclose()
            await _connect()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await _connect()
        try:
            yield
        finally:
            if state.get("stack") is not None:
                with contextlib.suppress(Exception):
                    await state["stack"].aclose()

    async def index(request):
        return FileResponse(agent.HERE / "ui.html", headers={
            **_SEC_HEADERS, "Content-Security-Policy": _PAGE_CSP})

    async def static_css(request):
        return FileResponse(agent.HERE / "static" / "app.css", media_type="text/css",
                            headers=_SEC_HEADERS)

    async def static_js(request):
        return FileResponse(agent.HERE / "static" / "app.js", media_type="application/javascript",
                            headers=_SEC_HEADERS)

    async def status(request):
        try:
            await _ensure_connected()
            r = (await asyncio.wait_for(state["client"].call_tool("pbeast_health", {}), 15)).data
            return JSONResponse({"pbeast": bool(r.get("healthy")), "detail": r.get("reason", ""),
                                 "model": model, "simulated": "PBEAST_URL" in os.environ},
                                headers=_SEC_HEADERS)
        except TimeoutError:
            return JSONResponse({"pbeast": False, "detail": "health check timed out",
                                 "model": model, "simulated": "PBEAST_URL" in os.environ},
                                status_code=504, headers=_SEC_HEADERS)
        except Exception as e:
            return JSONResponse({"pbeast": False, "detail": type(e).__name__,
                                 "model": model, "simulated": "PBEAST_URL" in os.environ},
                                status_code=503, headers=_SEC_HEADERS)

    async def reset(request):
        if _is_cross_site(request):
            return JSONResponse({"error": "cross-site request blocked"}, 403, headers=_SEC_HEADERS)
        raw = await request.body()
        if len(raw) <= MAX_BODY_BYTES:
            try:
                body = json.loads(raw) if raw else {}
                sid = body.get("session_id") if isinstance(body, dict) else None
                if isinstance(sid, str):
                    sessions.pop(sid, None)
            except ValueError:
                pass
        return JSONResponse({"ok": True}, headers=_SEC_HEADERS)

    async def ask(request):
        if _is_cross_site(request):
            return JSONResponse({"error": "cross-site request blocked"}, 403, headers=_SEC_HEADERS)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse({"error": "JSON required"}, 415, headers=_SEC_HEADERS)
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return JSONResponse({"error": "request body too large"}, 413, headers=_SEC_HEADERS)
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise TypeError("expected JSON object")
            q = body["question"].strip()
            req_sid = body.get("session_id")
            if req_sid is not None and not isinstance(req_sid, str):
                raise TypeError("session_id must be a string")
        except (ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({"error": "bad request"}, 400, headers=_SEC_HEADERS)
        if not 0 < len(q) <= MAX_QUESTION:
            return JSONResponse({"error": f"1 to {MAX_QUESTION} characters, please"}, 400,
                                headers=_SEC_HEADERS)

        sid = req_sid if (req_sid and req_sid in sessions) else secrets.token_hex(12)
        history = list(sessions.get(sid, []))

        async with sem:
            await _ensure_connected()
            req_calls: list[dict] = []
            token = _REQ_CALLS.set(req_calls)
            t0 = time.monotonic()
            try:
                if history:
                    reply = await asyncio.wait_for(
                        agent.answer(state["graph"], q, history=history), 180)
                else:
                    reply = await asyncio.wait_for(agent.answer(state["graph"], q), 180)
            except TimeoutError:
                return JSONResponse({"error": "No answer within 3 minutes."}, 504,
                                    headers=_SEC_HEADERS)
            except Exception as e:      # shown without details: they could contain settings
                print("error:", type(e).__name__)
                return JSONResponse({"error": f"The assistant failed ({type(e).__name__})."}, 500,
                                    headers=_SEC_HEADERS)
            finally:
                _REQ_CALLS.reset(token)

            if not reply.startswith("[No answer"):
                updated = [*history, {"role": "user", "content": q},
                           {"role": "assistant", "content": reply}][-2 * MAX_HISTORY_TURNS:]
                sessions[sid] = updated
                sessions.move_to_end(sid)
                while len(sessions) > MAX_SESSIONS:
                    sessions.popitem(last=False)

            return JSONResponse({
                "answer": reply,
                "warnings": _extract_warnings(reply),
                "calls": req_calls,
                "session_id": sid,
                "seconds": round(time.monotonic() - t0, 1),
            }, headers=_SEC_HEADERS)

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", index),
        Route("/static/app.css", static_css),
        Route("/static/app.js", static_js),
        Route("/api/status", status),
        Route("/api/ask", ask, methods=["POST"]),
        Route("/api/reset", reset, methods=["POST"]),
    ])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"Open http://127.0.0.1:{a.port}")
    uvicorn.run(make_app(a.model), host="127.0.0.1", port=a.port, log_level="warning")
