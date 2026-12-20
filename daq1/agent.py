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
import asyncio
from datetime import datetime, timezone
import json
import os
import pathlib

from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI
from tdaq_common import bridge, checks, keys, tdaq, validation
from tdaq_common.vocabulary import VOCABULARY
from tdaq_common.trace import Trace

HERE = pathlib.Path(__file__).parent
AIGW_URL = "https://aigw.cern.ch/"
DEFAULT_WEBIS = "http://127.0.0.1:8080"
DEFAULT_MODEL = "gpt-oss-20b"
MAX_HISTORY_TURNS = 6

SYSTEM_PROMPT = """You are a read-only assistant for the current values of the ATLAS Information
Service (IS), read through Webis. IS holds only current values: questions about the past belong to the
separate DAQ-2 (P-BEAST) assistant.

Rules:
1. Every fact about IS comes from a tool result in this conversation. Never invent values or names.
2. Questions that need no data (greetings, what you can do, what a tool is for) get a direct answer
   without tools.
3. You only read data. If asked to start, stop, change or restart anything, say you are read-only.
4. A partition is needed for most questions. Use the one the user names (in any letter case) or, with
   conversation history, the one used before. When you read data, say which partition you used. If
   none was named, ask which one; never assume ATLAS.
5. Listing IS objects also needs a server. If none was named, show the servers and ask which one.
6. Never pass empty or placeholder arguments.
7. Report what the tools return. If a tool returns available=false, give its reason and the options it
   lists: on reason `possible_typo`, ask "Did you mean <suggestions>?"; on reason `partition_not_in_is`,
   state that the partition is not currently present in IS and list the active partitions from
   `available_partitions` rather than claiming it is not running. If IS does not hold what was asked,
   say so and name where it may be: who sent a command is in the Run Control logs, ERS or the Access
   Manager; process details are in PMG; configuration is in OKS. Advice on an action is for the
   shifter or expert.
8. For the status of a partition, lead with the tool's `header` sentence, then mention fault, busy or
   errorReasons when present. If counts are not complete (`complete`=false), say they are partial.
9. Times: copy `cern_local` or `utc` with its zone label; never convert zones yourself. `is_updated` is
   when IS last updated the object, not when anything happened.
10. Answer concisely: one sentence that answers the question, then the key facts.
"""
SYSTEM_PROMPT += "\n" + VOCABULARY



def server_transport(webis_url: str | None = None) -> PythonStdioTransport:
    """Start `daq1/server.py` over MCP stdio with explicit Webis environment variables."""
    env = {"WEBIS_URL": webis_url or os.environ.get("WEBIS_URL", DEFAULT_WEBIS)}
    for key in ("WEBIS_TZ", "WEBIS_TIMEOUT", "TDAQ_SERVER_LOG"):
        if key in os.environ:
            env[key] = os.environ[key]
    return PythonStdioTransport(HERE / "server.py", env=env)


def load_key() -> str:
    return keys.load_key(HERE / ".env", HERE.parent / "daq2" / ".env")


POLICY = checks.Policy(
    source="IS",
    no_tool_hint=(
        "Every factual claim about IS must come from a tool. Call the appropriate tool with "
        "valid arguments (or ask the user if a required partition/server is missing)."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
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


def stamp_history_reply(reply: str, now: datetime | None = None) -> str:
    """Attach a live-snapshot timestamp to an assistant reply stored in conversation history."""
    cern_local = tdaq.describe(now or datetime.now(timezone.utc))["cern_local"]
    return f"{reply}\n\n[Live snapshot at {cern_local} — call a tool to re-check current status]"


def record_history_turn(history: list[dict], question: str, reply: str,
                        now: datetime | None = None) -> bool:
    """Append `(question, stamped reply)` to `history` if the reply is safe to retain."""
    if not checks.should_save_to_history(reply):
        return False
    history.extend([
        {"role": "user", "content": question},
        {"role": "assistant", "content": stamp_history_reply(reply, now=now)},
    ])
    if len(history) > 2 * MAX_HISTORY_TURNS:
        history[:] = history[-2 * MAX_HISTORY_TURNS:]
    return True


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
                if use_history:
                    record_history_turn(history, q, reply)


if __name__ == "__main__":
    asyncio.run(main())
