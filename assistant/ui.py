"""Local unified web UI for the combined ATLAS TDAQ assistant (Live IS + Archived P-BEAST).

    uv run python ui.py                     # http://127.0.0.1:8765
    uv run python ui.py --setup router      # default to Setup B (router)

Listens on localhost (127.0.0.1) only. The LLM API key stays inside this Python process and is
never sent to the browser. Carries over the security hardening of daq2/ui.py (strict CSP with
no inline scripts/styles, CSRF checks, 32 KB body cap, ContextVar call isolation, bounded
6-turn sessions) and adds dual IS/P-BEAST health indicators, Stage 4 Setup A/B/C switching,
and LIVE vs ARCHIVED tool call tagging.
"""

import argparse
import asyncio
import contextlib
import contextvars
import json
import os
import pathlib
import secrets
import time
from collections import OrderedDict
from urllib.parse import urlparse

import uvicorn
from fastmcp import Client
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route
from tdaq_common import bridge
from tdaq_common.trace import Trace

import routing
import setups
from transport import server_transport

HERE = pathlib.Path(__file__).resolve().parent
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
    "assistant_ui_req_calls", default=None
)


def _extract_warnings(reply: str) -> list[str]:
    """Extract structured guardrail banners ([Check:...], [Unverified:...], etc.) from reply."""
    return [line.strip() for line in reply.splitlines() if line.strip().startswith(_WARNING_PREFIXES)]


def _is_cross_site(request) -> bool:
    """Reject cross-site browser POSTs to localhost (CSRF defense)."""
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


def _structured_result(res) -> dict:
    """Extract dict payload from a FastMCP CallToolResult safely across FastMCP versions."""
    data = getattr(res, "data", None)
    if isinstance(data, dict):
        return data
    sc = getattr(res, "structured_content", None)
    return sc if isinstance(sc, dict) else {}


def make_app(model: str, default_setup: str = "single", transport=None) -> Starlette:
    default_setup = setups.normalize_setup(default_setup)
    sem = asyncio.Semaphore(MAX_CONCURRENT)
    reconnect_lock = asyncio.Lock()
    state: dict = {"stack": None, "runners": {}, "tools": []}
    sessions: OrderedDict[str, list[dict]] = OrderedDict()
    trace = Trace(path=os.environ.get("TDAQ_TRACE") or "", model=model)

    def _record_call(name: str, args: dict, result) -> None:
        trace.record(name, args, result)
        bucket = _REQ_CALLS.get()
        if bucket is not None:
            bucket.append({
                "tool": name,
                "side": routing.side_of(name) or "other",
                "args": args,
                "result": result,
            })

    async def _connect():
        stack = contextlib.AsyncExitStack()
        client = await stack.enter_async_context(Client(transport or server_transport()))
        tools = await bridge.mcp_tools(client, False, _record_call)
        state.update(stack=stack, client=client, tools=tools, runners={})
        state["runners"][default_setup] = setups.build_runner(default_setup, model, tools)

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

    def _get_runner(setup_name: str):
        runners = state["runners"]
        if setup_name not in runners:
            runners[setup_name] = setups.build_runner(setup_name, model, state["tools"])
        return runners[setup_name]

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
        return FileResponse(HERE / "ui.html", headers={
            **_SEC_HEADERS, "Content-Security-Policy": _PAGE_CSP})

    async def static_css(request):
        return FileResponse(HERE / "static" / "app.css", media_type="text/css",
                            headers=_SEC_HEADERS)

    async def static_js(request):
        return FileResponse(HERE / "static" / "app.js", media_type="application/javascript",
                            headers=_SEC_HEADERS)

    async def _check_live_is() -> dict:
        try:
            r = _structured_result(
                await asyncio.wait_for(state["client"].call_tool("now_list_partitions", {}), 20))
            ok = bool(r.get("available"))
            return {
                "healthy": ok,
                "detail": "" if ok else str(r.get("reason") or "unavailable"),
                "partitions": len(r.get("partitions") or []) if ok else 0,
                "replay": bool(os.environ.get("WEBIS_REPLAY")),
            }
        except TimeoutError:
            return {"healthy": False, "detail": "timed out", "partitions": 0,
                    "replay": bool(os.environ.get("WEBIS_REPLAY"))}
        except Exception as e:
            return {"healthy": False, "detail": type(e).__name__, "partitions": 0,
                    "replay": bool(os.environ.get("WEBIS_REPLAY"))}

    async def _check_pbeast() -> dict:
        try:
            r = _structured_result(
                await asyncio.wait_for(state["client"].call_tool("past_pbeast_health", {}), 15))
            ok = bool(r.get("healthy"))
            return {
                "healthy": ok,
                "detail": "" if ok else str(r.get("reason") or "unavailable"),
                "replay": bool(os.environ.get("PBEAST_REPLAY")),
                "simulated": "PBEAST_URL" in os.environ,
            }
        except TimeoutError:
            return {"healthy": False, "detail": "timed out",
                    "replay": bool(os.environ.get("PBEAST_REPLAY")),
                    "simulated": "PBEAST_URL" in os.environ}
        except Exception as e:
            return {"healthy": False, "detail": type(e).__name__,
                    "replay": bool(os.environ.get("PBEAST_REPLAY")),
                    "simulated": "PBEAST_URL" in os.environ}

    async def status(request):
        try:
            await _ensure_connected()
            live_is, pbeast = await asyncio.gather(_check_live_is(), _check_pbeast())
            payload = {
                "live_is": live_is,
                "pbeast": pbeast,
                "model": model,
                "default_setup": default_setup,
                "setups": list(setups.SETUPS),
                "meaning": os.environ.get("TDAQ_MEANING", "on"),
            }
            code = 200 if (live_is["healthy"] or pbeast["healthy"]) else 503
            return JSONResponse(payload, status_code=code, headers=_SEC_HEADERS)
        except Exception as e:
            return JSONResponse({
                "live_is": {"healthy": False, "detail": type(e).__name__},
                "pbeast": {"healthy": False, "detail": type(e).__name__},
                "model": model,
                "default_setup": default_setup,
                "setups": list(setups.SETUPS),
                "meaning": os.environ.get("TDAQ_MEANING", "on"),
            }, status_code=503, headers=_SEC_HEADERS)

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
            raw_setup = body.get("setup", default_setup)
            if not isinstance(raw_setup, str):
                raise TypeError("setup must be a string")
            chosen_setup = setups.normalize_setup(raw_setup)
        except (ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({"error": "bad request"}, 400, headers=_SEC_HEADERS)
        if not 0 < len(q) <= MAX_QUESTION:
            return JSONResponse({"error": f"1 to {MAX_QUESTION} characters, please"}, 400,
                                headers=_SEC_HEADERS)

        sid = req_sid if (req_sid and req_sid in sessions) else secrets.token_hex(12)
        history = list(sessions.get(sid, []))

        async with sem:
            await _ensure_connected()
            runner = _get_runner(chosen_setup)
            req_calls: list[dict] = []
            token = _REQ_CALLS.set(req_calls)
            t0 = time.monotonic()
            try:
                if history:
                    reply = await asyncio.wait_for(
                        runner.answer(q, trace=trace, history=history), 180)
                else:
                    reply = await asyncio.wait_for(runner.answer(q, trace=trace), 180)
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

            info = getattr(runner, "last_info", None)
            sides = sorted(routing.sides_used([c["tool"] for c in req_calls]))
            return JSONResponse({
                "answer": reply,
                "warnings": _extract_warnings(reply),
                "calls": req_calls,
                "sides": sides,
                "setup": chosen_setup,
                "route": info.route if info is not None else (routing.expected(q) or routing.BOTH),
                "bound_tools": info.bound_tools if info is not None else len(state["tools"]),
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
    ap = argparse.ArgumentParser(description="Unified ATLAS TDAQ Assistant Web UI (IS + P-BEAST).")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-s", "--setup", default="single",
                    choices=("single", "router", "multi", "A", "B", "C"),
                    help="Default Stage 4 setup: single (A), router (B), or multi (C)")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"Open http://127.0.0.1:{a.port}")
    uvicorn.run(make_app(a.model, default_setup=a.setup),
                host="127.0.0.1", port=a.port, log_level="warning")
