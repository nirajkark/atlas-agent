"""DAQ-2 CLI agent: ask questions about ARCHIVED ATLAS IS values from P-BEAST.

Architecture:
    LangGraph agent (CERN AI Gateway) --MCP/stdio--> daq2/server.py --HTTP GET--> P-BEAST

Run examples:
    uv run python agent.py                                    # interactive (history ON)
    uv run python agent.py --no-history -v                    # interactive (history OFF, verbose)
    uv run python agent.py -q "List archived partitions" -v   # single question, verbose
    uv run python agent.py -m qwen3-32b -v
"""

from __future__ import annotations

import argparse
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
DEFAULT_MODEL = "gpt-oss-20b"
MAX_HISTORY_TURNS = 6

SYSTEM_PROMPT = """You are a read-only assistant for archived ATLAS TDAQ data from P-BEAST.

Rules:
- Use the MCP tools for every factual claim about archived data. Never invent values or names.
- Do NOT call any tool for:
  1. Greetings or non-TDAQ messages (e.g. "I am Luigi", "hello"): reply briefly and ask how to help.
  2. Meta/help questions about your tools (e.g. "what are the available tools?", "what is get_series
     needed for?"): explain the tools directly without calling them.
  3. Pasted tables or data with no question: ask the user what they want to check.
  4. Questions about "now" / "currently": explain that P-BEAST is an archive and current values
     are served by the separate DAQ-1 (IS/Webis) agent.
  5. Clock times given without any time zone: ask whether the user means CERN local time or UTC;
     do not guess a zone or state DST/clock-change dates.
- Never pass empty or placeholder arguments (such as "", "example", "dummy", "2025-01-01T00:00")
  to any tool.
- Missing partition: if a partition-scoped question names no partition (and none was established
  earlier in the conversation), ask the user which partition they mean. NEVER default to ATLAS and
  NEVER invent example partition names (such as CMS or ATLAS-TEST) when asking.
  A partition name used on its own counts as naming it: "Was ATLAS running ...?" or "is initial
  in error?" name the partition ATLAS or initial; do not ask, pass that name to the tool.
- With conversation history: if the user already established a partition in an earlier turn and
  asks a follow-up without repeating it, reuse that partition and explicitly state in your answer
  which partition you queried.
- Run Control schema & limits (verified):
  - `RootController` (or `DefaultRootController` in `initial`) is an OBJECT name
    (`RunCtrl.RootController`) of IS class `RCStateInfo` — NEVER search `list_classes` for
    `"RootController"`.
  - P-BEAST `RCStateInfo` does NOT record WHO sent a command. If asked "Who sent the last
    command?", answer directly without searching `list_classes`: state that IS/P-BEAST does not
    record command senders and that Run Control logs, ERS, or Access Manager are needed.
  - Operational change advice ("Can I put application X out of membership / restart X?") cannot be
    answered from read-only archived telemetry (requires Configuration/OKS, Run Control, and shift
    procedures).
- Tool selection:
  - State at a point in time -> `get_state_at`.
  - State transitions in a time window OR the last N transitions (including when the last run
    started/stopped) -> `get_state_transitions` (pass `start` + `end` for a window, and/or `last_n`
    for the last N transitions).
  - Commands & transitions sent to the RootController (e.g. "when was the last command sent?",
    "what are the last 10 commands sent and when?") -> `get_rc_commands`.
  - Time spent in each state -> `get_state_durations`.
  - Run number / type / lumiblock -> `get_run_at`.
  - Controllers, faults, busy controllers, and transition times -> `get_controllers_at`.
  - Rates, rate statistics, counters, stream rates -> `get_rates_at`, `get_rate_statistics`,
    `get_counter_change`, `get_stream_rates_at`.
  - LHC beam energy & stable-beams flag (`initial`) -> `get_lhc_at`.
  - General discovery & raw series -> `list_partitions`, `list_classes`, `list_attributes`,
    `list_objects`, `list_known_series`, `get_known_series`, `get_series`.
- Timestamps: CERN time / CERN local time -> pass `timezone='CERN'`. Copy `cern_local` or `utc`
  verbatim from tool outputs with its zone label. Never convert time zones yourself. If the user
  writes CET or CEST, pass it verbatim as `timezone`.
- Never speculate WHY something happened: report only what changed and when, and note that the
  archive does not record causes.
- If a tool returns `available=false`, report the exact reason (and valid partition/class options
  if returned). Never claim "the archive does not contain X" — say you could not find it with
  your tools.
- Lead with a concise one-sentence answer, then only relevant factual details.
"""

CONTROL_REPLY = (
    "I can't control anything: this DAQ-2 assistant is strictly read-only and only reads "
    "archived values from P-BEAST."
)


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


def _needs_no_data(question: str, reply: str) -> bool:
    """Allow replies that ask for a missing time zone/partition or redirect 'now' to DAQ-1."""
    q, r = (
        re.sub(
            "[\u2010-\u2015\u202f\u00a0]",
            lambda m: " " if m[0] in "\u202f\u00a0" else "-",
            x.lower(),
        )
        for x in (question, reply)
    )
    has_zone = re.search(r"\b(utc|gmt|cern|cet|cest|geneva)\b|[+-]\d\d:\d\d", q)
    asks = "?" in r or re.search(r"\b(please|need to know|specify|clarify)\b", r)
    claims = re.search(r"\b(was|were) (not )?(\*+)?(not )?running\b", r)
    if not has_zone and asks and not claims and re.search(r"time ?zone|\bzone\b|\butc\b", r):
        return True
    if re.search(r"2.hours?.{0,20}limit|limit.{0,20}2.hours?|at most 2.hours?", r) and "?" in r:
        return True
    return bool(re.search(r"\b(now|currently|current|today)\b", q)) and "daq-1" in r


POLICY = checks.Policy(
    source="P-BEAST",
    no_tool_hint=(
        "Every factual claim about archived data must come from a tool. Call the appropriate tool "
        "with valid arguments (or ask the user if partition or time zone is missing)."
    ),
    malformed_hint="Use exact tool names and valid JSON arguments.",
    control_reply=CONTROL_REPLY,
    no_data_ok=_needs_no_data,
    overclaim=True,
    overclaim_hint=(
        "You said the archive does not contain something, but you only searched part of it. "
        "Check list_known_series and get_lhc_at; if still not found, say you could not find it "
        "with your tools."
    ),
    why=True,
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
