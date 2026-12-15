"""Supervisor Demo Console (separate localhost Web UI for live ATLAS TDAQ demonstrations).

    uv run python demo_ui.py                          # http://127.0.0.1:8765
    uv run python demo_ui.py --setup router --port 8766

Designed for live supervisor demos (eduVPN + Webis SSH tunnel, or offline replay fixtures):
- True Meaning Layer ON (44 tools) vs OFF (35 tools) via dedicated TDAQ_MEANING=on / off MCP
  child processes (scientifically identical to the published benchmark, not client filtering).
- Live 1-click Side-by-Side A/B Comparison (POST /api/compare) executing OFF and ON in parallel
  with isolated ContextVar tool buckets and independent Trace instances.
- Curated Demo Script sidebar (GET /api/demo-catalog) covering working cases, Meaning ON vs OFF
  proofs, safety/time/cause/abstention guardrails, live IS, unified routing, and ROS/domain tools.
- Built-in Scoreboard & Recorded Failure Gallery tab (zero latency backup).
- Localhost-only, strict CSP (no inline scripts/styles), CSRF checks, 32 KB body cap, bounded
  concurrency and sessions; LLM API key never leaves this process.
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

import backends
import demo_catalog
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
    "demo_ui_req_calls", default=None
)
_REQ_TRACE: contextvars.ContextVar[Trace | None] = contextvars.ContextVar(
    "demo_ui_req_trace", default=None
)


def _extract_warnings(reply: str) -> list[str]:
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
    data = getattr(res, "data", None)
    if isinstance(data, dict):
        return data
    sc = getattr(res, "structured_content", None)
    return sc if isinstance(sc, dict) else {}


def _normalize_meaning(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("on", "true", "1"):
            return True
        if low in ("off", "false", "0"):
            return False
    raise ValueError(f"invalid meaning value: {val!r}; expected 'on' or 'off'")


def _meaning_tool_names() -> frozenset[str]:
    return frozenset(f"past_{name}" for name in backends.daq2().MEANING_TOOLS)


def make_app(model: str, default_setup: str = "single",
             transport_on=None, transport_off=None) -> Starlette:
    default_setup = setups.normalize_setup(default_setup)
    sem = asyncio.Semaphore(MAX_CONCURRENT)
    locks = {True: asyncio.Lock(), False: asyncio.Lock()}
    pools: dict[bool, dict] = {
        True: {"stack": None, "client": None, "tools": [], "runners": {}},
        False: {"stack": None, "client": None, "tools": [], "runners": {}},
    }
    sessions: OrderedDict[str, list[dict]] = OrderedDict()
    meaning_tools = _meaning_tool_names()

    def _record_call(name: str, args: dict, result) -> None:
        tr = _REQ_TRACE.get()
        if tr is not None:
            tr.record(name, args, result)
        bucket = _REQ_CALLS.get()
        if bucket is not None:
            bucket.append({
                "tool": name,
                "side": routing.side_of(name) or "other",
                "is_meaning_tool": name in meaning_tools,
                "args": args,
                "result": result,
            })

    async def _connect(meaning_on: bool):
        pool = pools[meaning_on]
        stack = contextlib.AsyncExitStack()
        tx = (transport_on if meaning_on else transport_off) or server_transport(
            meaning="on" if meaning_on else "off"
        )
        client = await stack.enter_async_context(Client(tx))
        tools = await bridge.mcp_tools(client, False, _record_call)
        pool.update(stack=stack, client=client, tools=tools, runners={})

    async def _ensure_connected(meaning_on: bool):
        async with locks[meaning_on]:
            pool = pools[meaning_on]
            c = pool.get("client")
            if c is not None and getattr(c, "is_connected", lambda: True)():
                return
            old = pool.get("stack")
            if old is not None:
                with contextlib.suppress(Exception):
                    await old.aclose()
            await _connect(meaning_on)

    def _get_runner(meaning_on: bool, setup_name: str):
        pool = pools[meaning_on]
        if setup_name not in pool["runners"]:
            pool["runners"][setup_name] = setups.build_runner(
                setup_name, model, pool["tools"], meaning=meaning_on)
        return pool["runners"][setup_name]

    async def _run_one(question: str, setup_name: str, meaning_on: bool,
                       history: list[dict] | None = None) -> dict:
        await _ensure_connected(meaning_on)
        runner = _get_runner(meaning_on, setup_name)
        req_calls: list[dict] = []
        req_trace = Trace(path=os.environ.get("TDAQ_TRACE") or "", model=model)
        t_calls = _REQ_CALLS.set(req_calls)
        t_trace = _REQ_TRACE.set(req_trace)
        t0 = time.monotonic()
        try:
            if history:
                reply = await asyncio.wait_for(
                    runner.answer(question, trace=req_trace, history=history), 180)
            else:
                reply = await asyncio.wait_for(
                    runner.answer(question, trace=req_trace), 180)
        finally:
            _REQ_CALLS.reset(t_calls)
            _REQ_TRACE.reset(t_trace)

        info = getattr(runner, "last_info", None)
        sides = sorted(routing.sides_used([c["tool"] for c in req_calls]))
        return {
            "meaning": "on" if meaning_on else "off",
            "answer": reply,
            "warnings": _extract_warnings(reply),
            "calls": req_calls,
            "sides": sides,
            "setup": setup_name,
            "route": info.route if info is not None else (routing.expected(question) or routing.BOTH),
            "bound_tools": info.bound_tools if info is not None else len(pools[meaning_on]["tools"]),
            "meaning_tools_used": sorted({c["tool"] for c in req_calls if c["is_meaning_tool"]}),
            "seconds": round(time.monotonic() - t0, 1),
        }

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await _connect(True)
        try:
            yield
        finally:
            for m in (True, False):
                st = pools[m].get("stack")
                if st is not None:
                    with contextlib.suppress(Exception):
                        await st.aclose()

    async def index(request):
        return FileResponse(HERE / "demo_ui.html", headers={
            **_SEC_HEADERS, "Content-Security-Policy": _PAGE_CSP})

    async def static_css(request):
        return FileResponse(HERE / "static" / "demo.css", media_type="text/css",
                            headers=_SEC_HEADERS)

    async def static_js(request):
        return FileResponse(HERE / "static" / "demo.js", media_type="application/javascript",
                            headers=_SEC_HEADERS)

    async def catalog_ep(request):
        return JSONResponse(demo_catalog.build_catalog(), headers=_SEC_HEADERS)

    async def _check_live_is() -> dict:
        try:
            r = _structured_result(
                await asyncio.wait_for(
                    pools[True]["client"].call_tool("now_list_partitions", {}), 20))
            ok = bool(r.get("available"))
            return {
                "healthy": ok,
                "detail": "" if ok else str(r.get("reason") or "unavailable"),
                "partitions": len(r.get("partitions") or []) if ok else 0,
                "replay": bool(os.environ.get("WEBIS_REPLAY")),
                "webis_url": os.environ.get("WEBIS_URL", "http://127.0.0.1:8080"),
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
                await asyncio.wait_for(
                    pools[True]["client"].call_tool("past_pbeast_health", {}), 15))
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
            await _ensure_connected(True)
            live_is, pbeast = await asyncio.gather(_check_live_is(), _check_pbeast())
            payload = {
                "live_is": live_is,
                "pbeast": pbeast,
                "model": model,
                "default_setup": default_setup,
                "setups": list(setups.SETUPS),
                "tools_on": len(pools[True]["tools"]),
                "meaning_tool_count": len(meaning_tools),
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
            }, status_code=503, headers=_SEC_HEADERS)

    async def _parse_json_post(request):
        if _is_cross_site(request):
            return None, JSONResponse({"error": "cross-site request blocked"}, 403, headers=_SEC_HEADERS)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return None, JSONResponse({"error": "JSON required"}, 415, headers=_SEC_HEADERS)
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return None, JSONResponse({"error": "request body too large"}, 413, headers=_SEC_HEADERS)
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise TypeError("expected JSON object")
            q = body["question"].strip()
            raw_setup = body.get("setup", default_setup)
            if not isinstance(raw_setup, str):
                raise TypeError("setup must be a string")
            chosen_setup = setups.normalize_setup(raw_setup)
        except (ValueError, KeyError, TypeError, AttributeError):
            return None, JSONResponse({"error": "bad request"}, 400, headers=_SEC_HEADERS)
        if not 0 < len(q) <= MAX_QUESTION:
            return None, JSONResponse({"error": f"1 to {MAX_QUESTION} characters, please"}, 400,
                                      headers=_SEC_HEADERS)
        return (body, q, chosen_setup), None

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
        parsed, err = await _parse_json_post(request)
        if err is not None:
            return err
        body, q, chosen_setup = parsed
        try:
            meaning_on = _normalize_meaning(body.get("meaning", "on"))
            req_sid = body.get("session_id")
            if req_sid is not None and not isinstance(req_sid, str):
                raise TypeError("session_id must be a string")
        except (ValueError, TypeError):
            return JSONResponse({"error": "bad request"}, 400, headers=_SEC_HEADERS)

        sid = req_sid if (req_sid and req_sid in sessions) else secrets.token_hex(12)
        history = list(sessions.get(sid, []))

        async with sem:
            try:
                res = await _run_one(q, chosen_setup, meaning_on, history=history)
            except TimeoutError:
                return JSONResponse({"error": "No answer within 3 minutes."}, 504,
                                    headers=_SEC_HEADERS)
            except Exception as e:
                print("demo_ui error:", type(e).__name__)
                return JSONResponse({"error": f"The assistant failed ({type(e).__name__})."}, 500,
                                    headers=_SEC_HEADERS)

            if not res["answer"].startswith("[No answer"):
                updated = [*history, {"role": "user", "content": q},
                           {"role": "assistant", "content": res["answer"]}][-2 * MAX_HISTORY_TURNS:]
                sessions[sid] = updated
                sessions.move_to_end(sid)
                while len(sessions) > MAX_SESSIONS:
                    sessions.popitem(last=False)

            return JSONResponse({**res, "session_id": sid}, headers=_SEC_HEADERS)

    async def compare(request):
        """Run Meaning Layer OFF and Meaning Layer ON in parallel for a live A/B comparison."""
        parsed, err = await _parse_json_post(request)
        if err is not None:
            return err
        _, q, chosen_setup = parsed

        async with sem:
            try:
                res_off, res_on = await asyncio.gather(
                    _run_one(q, chosen_setup, meaning_on=False),
                    _run_one(q, chosen_setup, meaning_on=True),
                )
            except TimeoutError:
                return JSONResponse({"error": "Comparison timed out (3 minutes)."}, 504,
                                    headers=_SEC_HEADERS)
            except Exception as e:
                print("demo_ui compare error:", type(e).__name__)
                return JSONResponse({"error": f"Comparison failed ({type(e).__name__})."}, 500,
                                    headers=_SEC_HEADERS)

            return JSONResponse({
                "question": q,
                "setup": chosen_setup,
                "model": model,
                "off": res_off,
                "on": res_on,
                "diff": {
                    "meaning_tools_used": res_on["meaning_tools_used"],
                    "bound_delta": res_on["bound_tools"] - res_off["bound_tools"],
                    "warnings_off": len(res_off["warnings"]),
                    "warnings_on": len(res_on["warnings"]),
                    "calls_off": len(res_off["calls"]),
                    "calls_on": len(res_on["calls"]),
                },
            }, headers=_SEC_HEADERS)

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", index),
        Route("/static/demo.css", static_css),
        Route("/static/demo.js", static_js),
        Route("/api/status", status),
        Route("/api/demo-catalog", catalog_ep),
        Route("/api/ask", ask, methods=["POST"]),
        Route("/api/compare", compare, methods=["POST"]),
        Route("/api/reset", reset, methods=["POST"]),
    ])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="ATLAS TDAQ Supervisor Demo Console (Live IS + P-BEAST, Meaning ON vs OFF).")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-s", "--setup", default="single",
                    choices=("single", "router", "multi", "A", "B", "C"),
                    help="Default Stage 4 setup: single (A), router (B), or multi (C)")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"Supervisor Demo Console -> http://127.0.0.1:{a.port}")
    uvicorn.run(make_app(a.model, default_setup=a.setup),
                host="127.0.0.1", port=a.port, log_level="warning")
