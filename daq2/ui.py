"""Local web page for asking the agent questions.

    uv run python ui.py              # http://127.0.0.1:8765
Listens on this computer only. The LLM key stays in this process; the page never sees it.
"""

import argparse
import asyncio
import contextlib
import contextvars
import os
import time

import uvicorn
from fastmcp import Client
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

import agent

MAX_QUESTION = 500
MAX_CONCURRENT = 4
_REQ_CALLS: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar(
    "ui_req_calls", default=None
)


def make_app(model: str, transport=None) -> Starlette:
    sem = asyncio.Semaphore(MAX_CONCURRENT)
    reconnect_lock = asyncio.Lock()
    state: dict = {"stack": None}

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
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'"})

    async def status(request):
        try:
            await _ensure_connected()
            r = (await asyncio.wait_for(state["client"].call_tool("pbeast_health", {}), 15)).data
            return JSONResponse({"pbeast": bool(r.get("healthy")), "detail": r.get("reason", ""),
                                 "model": model, "simulated": "PBEAST_URL" in os.environ})
        except TimeoutError:
            return JSONResponse({"pbeast": False, "detail": "health check timed out",
                                 "model": model, "simulated": "PBEAST_URL" in os.environ}, 504)
        except Exception as e:
            return JSONResponse({"pbeast": False, "detail": type(e).__name__,
                                 "model": model, "simulated": "PBEAST_URL" in os.environ}, 503)

    async def ask(request):
        # Requiring JSON makes browsers refuse such requests from other websites.
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse({"error": "JSON required"}, 415)
        try:
            q = (await request.json())["question"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({"error": "bad request"}, 400)
        if not 0 < len(q) <= MAX_QUESTION:
            return JSONResponse({"error": f"1 to {MAX_QUESTION} characters, please"}, 400)
        async with sem:
            await _ensure_connected()
            req_calls: list[dict] = []
            token = _REQ_CALLS.set(req_calls)
            t0 = time.monotonic()
            try:
                reply = await asyncio.wait_for(agent.answer(state["graph"], q), 180)
            except TimeoutError:
                return JSONResponse({"error": "No answer within 3 minutes."}, 504)
            except Exception as e:      # shown without details: they could contain settings
                print("error:", type(e).__name__)
                return JSONResponse({"error": f"The assistant failed ({type(e).__name__})."}, 500)
            finally:
                _REQ_CALLS.reset(token)
            return JSONResponse({"answer": reply, "calls": req_calls,
                                 "seconds": round(time.monotonic() - t0, 1)})

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", index), Route("/api/status", status), Route("/api/ask", ask, methods=["POST"])])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"Open http://127.0.0.1:{a.port}")
    uvicorn.run(make_app(a.model), host="127.0.0.1", port=a.port, log_level="warning")
