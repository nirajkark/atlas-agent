"""DAQ-2 CLI agent: ask questions about ARCHIVED ATLAS IS values from P-BEAST.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP/stdio--> daq2/server.py --HTTP GET--> P-BEAST

Run examples:
    uv run python agent.py                                    # interactive (history ON)
    uv run python agent.py --no-history -v                    # interactive (history OFF, verbose)
    uv run python agent.py -q "List archived partitions" -v   # single question, verbose
    uv run python agent.py -m gpt-oss-20b -v
"""

from __future__ import annotations

import argparse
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
DEFAULT_MODEL = "qwen3.8-27b-fp16"
MAX_HISTORY_TURNS = 6

SYSTEM_PROMPT = """You are a read-only assistant for archived ATLAS TDAQ data, which you read from
P-BEAST. Questions about current values belong to the separate DAQ-1 (IS) assistant.

Rules:
1. Every fact about archived data must come from a tool result in this conversation. Never invent
   values or names.
2. Some questions need no data: greetings, what you can do, what a tool is for. Answer them
   directly, without tools. If the user pastes a table or log without a question, ask what they
   want to check.
3. You only read data. If asked to start, stop, change or restart anything, say that you are
   read-only.
4. Most questions need a partition. Use the partition the user names, in any letter case ("Was
   ATLAS running ...?" names ATLAS). If an earlier question in this conversation named a partition,
   you may also use it. If no partition was named, ask which one. Never assume ATLAS. When you
   read data, say which partition you used.
5. Most questions also need a time zone. If the user gives a clock time without one, ask whether it
   is CERN local time or UTC; do not choose one yourself. Pass the zone the user gave:
   `timezone='CERN'` for CERN local time, `timezone='UTC'` for UTC, or CET or CEST as written.
6. A time window can be at most 2 hours. For a longer period, ask for a shorter one.
7. Never pass empty or placeholder values as tool arguments.
8. Report what the tools return. If a tool returns available=false, give its reason and the options
   it lists. Never say the archive does not contain something; say your tools did not find it.
9. If P-BEAST does not record what was asked, say so and name where it may be: who sent a command
   is in the Run Control logs, ERS or the Access Manager; configuration is in OKS. Advice on what to
   do is for the shifter or expert.
10. Never give a cause: the archive records what changed and when, not why.
11. For "was it running at T?", start with the tool's `summary` sentence.
12. When you give a time, copy the tool's `cern_local` or `utc` value with its zone label. Never
    convert between zones yourself. `published_before` and `published_after` belong to the value
    they are listed with: they are times when that same value was archived, not times when anything
    changed.
13. Answer briefly: one sentence that answers the question, then the key facts.
"""
SYSTEM_PROMPT += "\n" + VOCABULARY



def server_transport() -> PythonStdioTransport:
    """Start `daq2/server.py` over MCP stdio with explicit P-BEAST environment variables."""
    env = {
        k: os.environ[k]
        for k in ("PBEAST_URL", "PBEAST_CA_BUNDLE", "TDAQ_SERVER_LOG")
        if k in os.environ
    }
    return PythonStdioTransport(HERE / "server.py", env=env)


def load_key() -> str:
    return keys.load_key(HERE / ".env", HERE.parent / "daq1" / ".env")


POLICY = checks.Policy(
    source="P-BEAST",
    no_tool_hint=(
        "Every fact about archived data must come from a tool. Call the right tool with valid "
        "arguments, or, if the partition or time zone is missing, ask the user."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    grounding=os.environ.get("TDAQ_GROUNDING", "mark"),
    pre_check=validation.missing_timezone_gate,
)

TRACE = Trace(model="")
mcp_tools = bridge.mcp_tools


def build(model: str, tools, *, verbose: bool = False, seed: int | None = 0):
    TRACE.model = model
    kwargs = {"model": model, "base_url": AIGW_URL, "api_key": load_key(),
              "temperature": 0, "timeout": 120, "max_retries": 1}
    if seed is not None:
        kwargs["seed"] = seed
    if verbose:
        kwargs["callbacks"] = [checks.VerboseLLMCallback(model)]
    llm = ChatOpenAI(**kwargs)
    return create_agent(llm, tools, system_prompt=SYSTEM_PROMPT).with_config(
        recursion_limit=checks.recursion_limit()
    )


async def answer(agent, question: str, trace: Trace | None = None,
                 history: list[dict] | None = None) -> str:
    trace = trace or TRACE
    trace.start()
    res = await checks.run(agent, question, POLICY, history=history)
    trace.write(question, res)
    return res.text


def record_history_turn(history: list[dict], question: str, reply: str) -> bool:
    """Append `(question, reply)` to `history` if the reply is safe to retain."""
    if not checks.should_save_to_history(reply):
        return False
    history.extend([
        {"role": "user", "content": question},
        {"role": "assistant", "content": reply},
    ])
    if len(history) > 2 * MAX_HISTORY_TURNS:
        history[:] = history[-2 * MAX_HISTORY_TURNS:]
    return True


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="DAQ-2 agent for archived ATLAS IS data via P-BEAST.")
    ap.add_argument("-q", "--question", help="ask one question and exit")
    ap.add_argument("-m", "--model", default=DEFAULT_MODEL,
                    help=f"CERN AI Gateway model (default: {DEFAULT_MODEL})")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print LLM request timestamps, tool calls, and P-BEAST HTTP queries")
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

    async with Client(server_transport()) as client:
        tools = await mcp_tools(client, args.verbose, TRACE.record)
        agent = build(args.model, tools, verbose=args.verbose, seed=args.seed)

        if args.question:
            print(await answer(agent, args.question))
            return

        hist_label = "ON" if use_history else "OFF"
        print(
            f"DAQ-2 agent ({args.model}, history={hist_label}). "
            "Type /reset to clear history, /exit or Ctrl-D to quit."
        )
        history: list[dict] = []
        while True:
            try:
                q = validation.read_terminal_input("\n> ")
            except (EOFError, KeyboardInterrupt):
                return
            if q.lower() == "/exit":
                return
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
