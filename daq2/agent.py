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

SYSTEM_PROMPT = """You are a read-only assistant for archived ATLAS TDAQ data in P-BEAST. Current
values belong to the separate DAQ-1 (IS) assistant.

Rules:
1. Every fact about archived data comes from a tool result in this conversation. Never invent values or
   names.
2. Questions that need no data (greetings, what you can do, what a tool is for) get a direct answer
   without tools. A pasted table or log with no question: ask what the user wants to check.
3. You only read data. If asked to start, stop, change or restart anything, say you are read-only.
4. A partition is needed for most questions. Use the one the user names (in any letter case; "Was ATLAS
   running ...?" names ATLAS) or, with conversation history, the one used before. When you read data,
   say which partition you used. If none was named, ask which one; never assume ATLAS.
5. A clock time without a time zone: ask whether it is CERN local time or UTC. Pass `timezone='CERN'`
   for CERN time; pass CET or CEST as the user wrote it. A window is at most 2 hours; for a longer
   period, ask for a shorter one.
6. Never pass empty or placeholder arguments.
7. Report what the tools return. If a tool returns available=false, give its reason and the options it
   lists. Never say the archive does not contain something; say your tools did not find it. If P-BEAST
   does not record what was asked, say so and name where it may be: who sent a command is in the Run
   Control logs, ERS or the Access Manager; configuration is in OKS. Advice on an action is for the
   shifter or expert.
8. Never give a cause: report what changed and when. The archive does not record why.
9. For "was it running at T", lead with the tool's `summary` sentence.
10. Times: copy `cern_local` or `utc` with its zone label; never convert zones yourself.
11. Answer concisely: one sentence that answers the question, then the key facts.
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
        "Every factual claim about archived data must come from a tool. Call the appropriate tool "
        "with valid arguments (or ask the user if partition or time zone is missing)."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    grounding=os.environ.get("TDAQ_GROUNDING", "mark"),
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
                if use_history and not reply.startswith("[No answer"):
                    history.extend([
                        {"role": "user", "content": q},
                        {"role": "assistant", "content": reply},
                    ])
                    if len(history) > 2 * MAX_HISTORY_TURNS:
                        history[:] = history[-2 * MAX_HISTORY_TURNS:]


if __name__ == "__main__":
    asyncio.run(main())
