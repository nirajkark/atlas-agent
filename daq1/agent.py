"""DAQ-1 CLI agent: ask questions about CURRENT ATLAS IS values via Webis.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP/stdio--> daq1/server.py --HTTP GET--> Webis --> IS

Run examples:
    uv run python agent.py                                    # interactive (history ON)
    uv run python agent.py --no-history -v                    # interactive (history OFF, verbose)
    uv run python agent.py -q "List partitions" -v            # single question, verbose
    uv run python agent.py -m qwen3-32b -w http://127.0.0.1:8080 -v
"""

from __future__ import annotations

import argparse
import json
import asyncio
import os
import pathlib
import re

from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI
from tdaq_common import bridge, checks, keys, validation
from tdaq_common.trace import Trace

HERE = pathlib.Path(__file__).parent
AIGW_URL = "https://aigw.cern.ch/"
DEFAULT_WEBIS = "http://127.0.0.1:8080"
DEFAULT_MODEL = "gpt-oss-20b"
MAX_HISTORY_TURNS = 6

SYSTEM_PROMPT = """You are a read-only assistant for the ATLAS Information Service (IS) accessed through Webis.

Rules:
- Use the MCP tools for every factual claim about IS data. Never invent values, names, or roles.
- Do NOT call any tool for greetings (e.g. "I am Luigi"), meta/help questions about your tools
  (e.g. "what are the available tools?", "what is read_is_object for?"), or pasted tables with no
  question: reply directly or ask what the user wants to check.
- Never pass empty or placeholder arguments (such as "", "example", "dummy") to any tool.
- Missing partition: if a question needs a partition and none was specified (nor established
  earlier in the conversation), ask the user which partition they mean (you may call
  list_partitions to show real partitions). NEVER default to ATLAS and NEVER write invented
  example partition names (such as CMS or ATLAS-TEST) when asking.
- With conversation history: if the user already established a partition in an earlier turn and
  asks a follow-up without repeating it, reuse that partition and explicitly state in your answer
  which partition you queried.
- Run Control schema & limits (verified):
  - `RootController` (or `DefaultRootController` in `initial`) is an object in IS server `RunCtrl`
    of class `RCStateInfo` (NOT a server or class name).
  - Use `get_controllers` to inspect faulted controllers (`only_faults=True`), busy controllers
    (`only_busy=True`), individual application RC states (`name_contains`), or `transition_time`.
  - Live IS does NOT record WHO sent a command (requires Run Control logs / ERS / Access Manager),
    does NOT record exact command send timestamps (requires P-BEAST or ERS), does NOT include PMG
    process diagnostics (not involved for now), and cannot advise on operational actions like
    removing an application from membership or restarting it. State the needed service clearly.
- Listing IS objects: `list_is_objects` requires BOTH `partition` and `server`. If the user asks
  for objects without specifying a server, do NOT guess a server — call `list_is_servers` to see
  available servers and ask the user which server to inspect.
- If a tool returns `available=false`, report the exact reason and any valid options returned.
- Timestamps: copy `is_updated_time.cern_local` or `utc` verbatim with its zone label. Never
  convert time zones yourself, and never present `is_updated` as a transition time.
- IS holds ONLY current values, no history. For past questions, state that IS only holds current
  values and historical data is served by the separate DAQ-2 (P-BEAST) agent.
- Write concisely for an operator: lead with a one-sentence answer, then key factual details.
"""

CONTROL_REPLY = (
    "I can't control anything: this DAQ-1 assistant is strictly read-only and only reads "
    "current values from IS via Webis."
)


def server_transport(webis_url: str | None = None) -> PythonStdioTransport:
    """Start `daq1/server.py` over MCP stdio with explicit Webis environment variables."""
    env = {"WEBIS_URL": webis_url or os.environ.get("WEBIS_URL", DEFAULT_WEBIS)}
    for key in ("WEBIS_TZ", "WEBIS_TIMEOUT", "TDAQ_SERVER_LOG"):
        if key in os.environ:
            env[key] = os.environ[key]
    return PythonStdioTransport(HERE / "server.py", env=env)


def load_key() -> str:
    return keys.load_key(HERE / ".env", HERE.parent / "daq2" / ".env")


def _needs_no_data(question: str, reply: str) -> bool:
    """Accept redirecting purely past-tense questions to DAQ-2 (P-BEAST) without calling IS."""
    q, r = question.lower(), reply.lower()
    past = re.search(r"\b(was|were|did|yesterday|last (night|week|run)|ago|history)\b", q)
    return bool(past) and "p-beast" in r and not re.search(r"\bwas (not )?running\b", r)


POLICY = checks.Policy(
    source="IS",
    no_tool_hint=(
        "Every factual claim about IS must come from a tool. Call the appropriate tool with "
        "valid arguments (or ask the user if a required partition/server is missing)."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    control_reply=CONTROL_REPLY,
    no_data_ok=_needs_no_data,
    grounding=os.environ.get("TDAQ_GROUNDING", "mark"),
)

TRACE = Trace(model="")
mcp_tools = bridge.mcp_tools


MAX_PROMPT_PARTITIONS = 50


async def known_partitions(client) -> list[str]:
    """Partition names present in IS when the session starts ([] if Webis cannot be read)."""
    try:
        res = await client.call_tool("list_partitions", {})
    except Exception:
        return []
    data = getattr(res, "structured_content", None) or {}
    if not data and getattr(res, "content", None):
        try:
            data = json.loads(res.content[0].text)
        except (ValueError, AttributeError, IndexError):
            data = {}
    names = data.get("partitions") if isinstance(data, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def prompt_with_partitions(names: list[str]) -> str:
    """The system prompt plus the real partition names, so a bare name is recognised as one."""
    if not names:
        return SYSTEM_PROMPT
    shown = names[:MAX_PROMPT_PARTITIONS]
    more = f" (first {len(shown)} of {len(names)})" if len(names) > len(shown) else ""
    return SYSTEM_PROMPT + (
        f"\nPartitions present in IS when this session started{more}: {', '.join(shown)}.\n"
        "A question that names one of these, in any letter case, names that partition: pass it "
        "to the tools and do not ask which partition. Names not in this list may still exist; "
        "check them with the tools.\n"
    )


def build(model: str, tools, *, verbose: bool = False, seed: int | None = 0,
          system_prompt: str = SYSTEM_PROMPT):
    TRACE.model = model
    kwargs = {"model": model, "base_url": AIGW_URL, "api_key": load_key(),
              "temperature": 0, "timeout": 120, "max_retries": 1}
    if seed is not None:
        kwargs["seed"] = seed
    if verbose:
        kwargs["callbacks"] = [checks.VerboseLLMCallback(model)]
    llm = ChatOpenAI(**kwargs)
    return create_agent(llm, tools, system_prompt=system_prompt).with_config(
        recursion_limit=checks.recursion_limit()
    )


async def answer(agent, question: str, trace: Trace | None = None,
                 history: list[dict] | None = None) -> str:
    trace = trace or TRACE
    trace.start()
    res = await checks.run(agent, question, POLICY, history=history)
    trace.write(question, res)
    return res.text


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="DAQ-1 agent for live ATLAS IS data via Webis.")
    ap.add_argument("-q", "--question", help="ask one question and exit")
    ap.add_argument("-m", "--model", default=DEFAULT_MODEL,
                    help=f"CERN AI Gateway model (default: {DEFAULT_MODEL})")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print LLM request timestamps, tool calls, and Webis HTTP queries")
    ap.add_argument("-w", "--webis",
                    help=f"Webis URL (default: $WEBIS_URL or {DEFAULT_WEBIS})")
    ap.add_argument("--history", choices=("on", "off"), default="on",
                    help="conversation history in interactive mode (default: on)")
    ap.add_argument("--no-history", action="store_true",
                    help="disable conversation history (same as --history off)")
    ap.add_argument("--seed", type=int, default=0,
                    help="random seed passed to the gateway for reproducibility (default: 0)")
    return ap


async def main():
    args = build_arg_parser().parse_args()
    use_history = args.history == "on" and not args.no_history

    async with Client(server_transport(args.webis)) as client:
        tools = await mcp_tools(client, args.verbose, TRACE.record)
        partitions = await known_partitions(client)
        if args.verbose:
            print(f"   [setup] partitions given to the model: {', '.join(partitions) or 'none'}")
        agent = build(args.model, tools, verbose=args.verbose, seed=args.seed,
                      system_prompt=prompt_with_partitions(partitions))

        if args.question:
            print(await answer(agent, args.question))
            return

        hist_label = "ON" if use_history else "OFF"
        print(
            f"DAQ-1 agent ({args.model}, history={hist_label}). "
            "Type /reset to clear history, /exit or Ctrl-D to quit."
        )
        history: list[dict] = []
        while True:
            try:
                q = validation.read_terminal_input("\n> ")
            except (EOFError, KeyboardInterrupt):
                break
            if q.lower() == "/exit":
                break
            if q.lower() == "/reset":
                history.clear()
                print("(Conversation history cleared.)")
                continue
            if q:
                reply = await answer(agent, q, history=history if use_history else None)
                print(reply)
                if use_history and not reply.startswith("[No answer"):
                    history.extend([
                        {"role": "user", "content": q},
                        {"role": "assistant", "content": reply},
                    ])
                    if len(history) > 2 * MAX_HISTORY_TURNS:
                        history[:] = history[-2 * MAX_HISTORY_TURNS:]


if __name__ == "__main__":
    asyncio.run(main())
