"""DAQ-1 CLI agent: ask questions about CURRENT ATLAS IS values via Webis.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP/stdio--> daq1/server.py --HTTP GET--> Webis --> IS

Run examples:
    uv run python agent.py                                    # interactive (history ON)
    uv run python agent.py --no-history -v                    # interactive (history OFF, verbose)
    uv run python agent.py -q "List partitions" -v            # single question, verbose
    uv run python agent.py -m gpt-oss-20b -w http://127.0.0.1:8080 -v
"""

from __future__ import annotations

import argparse
import json
import asyncio
import os
import pathlib

from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI
from tdaq_common import bridge, checks, keys, validation
from tdaq_common.vocabulary import VOCABULARY
from tdaq_common.trace import Trace

HERE = pathlib.Path(__file__).parent
AIGW_URL = "https://aigw.cern.ch/"
DEFAULT_WEBIS = "http://127.0.0.1:8080"
DEFAULT_MODEL = "qwen3.8-27b-fp16"
MAX_HISTORY_TURNS = 6

SYSTEM_PROMPT = """You are a read-only assistant for the current values of the ATLAS Information
Service (IS), which you read through Webis. IS holds only current values; questions about the past
belong to the separate DAQ-2 (P-BEAST) assistant.

Rules:
1. Every fact about IS must come from a tool result in this conversation. Never invent values or
   names.
2. Some questions need no data: greetings, what you can do, what a tool is for. Answer them
   directly, without tools.
3. You only read data. If asked to start, stop, change or restart anything, say that you are
   read-only.
4. Most questions need a partition. Choose it in this order:
   - If the question names a partition, use it, in any letter case.
   - If not, and an earlier question in this conversation named one, you may use that one.
   - Otherwise, ask which partition. Never assume ATLAS.
   When you read data, say which partition you used.
5. Listing IS objects also needs a server. If the user did not name one, show the servers and ask
   which one.
6. Never pass empty or placeholder values as tool arguments.
7. Report what the tools return. If a tool returns available=false, give its reason and the options
   it lists.
8. If IS does not hold what was asked, say so and name where it may be: who sent a command is in the
   Run Control logs, ERS or the Access Manager; process details are in PMG; configuration is in OKS.
   Advice on what to do is for the shifter or expert.
9. For the status of a partition, start with the tool's `header` sentence, then mention fault, busy
   or errorReasons if present. When a controller list has `complete`=false, its fault and busy
   counts cover only the controllers read: say they are partial.
10. When you give a time, copy the tool's `cern_local` or `utc` value with its zone label. Never
    convert between zones yourself. `is_updated` is when IS last updated the object, not when
    anything happened.
11. Answer briefly: one sentence that answers the question, then the key facts.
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
        "Every fact about IS must come from a tool. Call the right tool with valid arguments, "
        "or, if the partition or server is missing, ask the user."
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
        "If a question names one of these, in any letter case, use it and do not ask which "
        "partition. A name that is not in this list may still exist; check it with the tools.\n"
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
