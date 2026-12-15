"""The combined assistant: one agent over the now_* (IS) and past_* (P-BEAST) tools.

    uv run python agent.py -v -q "Is ATLAS running, and was it running at 08:00 CERN time yesterday?"
Needs AIGW_API_KEY (environment, or .env in ../daq2 or ../daq1), Webis for now_* answers and
P-BEAST (or PBEAST_REPLAY) for past_* answers.
"""

import argparse
import asyncio
import os

from fastmcp import Client
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI
from tdaq_common import bridge, checks, keys
from tdaq_common.trace import Trace

import backends
import prompt
import routing
from transport import server_transport

AIGW_URL = "https://aigw.cern.ch/"
TRACE = Trace(model="")

CONTROL_REPLY = ("I can't control anything: this assistant only reads current values from IS and "
                 "archived values from P-BEAST.")


def _needs_no_data(question: str, reply: str) -> bool:
    """Asking for a missing time zone is a correct reply without data (DAQ-2's rule); but a
    question about the present always needs IS."""
    if routing.expected(question) == routing.NOW:
        return False
    return backends.daq2_agent()._needs_no_data(question, reply)


POLICY = checks.Policy(
    source="IS or P-BEAST",
    no_tool_hint=("Every fact must come from a tool: use now_* tools for the present, past_* "
                  "tools for a past time, then answer."),
    malformed_hint="Use the exact tool names (now_* or past_*) and valid JSON arguments.",
    control_reply=CONTROL_REPLY,
    no_data_ok=_needs_no_data,
    overclaim=True,
    overclaim_hint="you said the archive does not contain something, but you only searched part "
                   "of it. Check past_list_known_series and past_get_lhc_at; if still not found, "
                   "say you could not find it with your tools.",
    why=True,
    grounding=os.environ.get("TDAQ_GROUNDING", "mark"),
)


def with_notes(question: str, res: checks.Result, calls: list[dict]) -> checks.Result:
    """Add the now/past warnings of routing.notes under a checked reply."""
    if "control" in res.checks or res.text.startswith("[No answer"):
        return res
    found = routing.notes(question, res.text, routing.sides_used(calls))
    if found:
        res.text = res.text + "\n\n" + "\n".join(found)
        res.checks.append("route")
    return res


async def answer(agent, question: str, trace: Trace | None = None,
                 history: list[dict] | None = None) -> str:
    trace = trace or TRACE
    trace.start()
    res = with_notes(question, await checks.run(agent, question, POLICY, history=history),
                     trace.calls)
    trace.write(question, res)
    return res.text


def load_key() -> str:
    root = backends.ROOT
    return keys.load_key(root / "assistant" / ".env", root / "daq2" / ".env", root / "daq1" / ".env")


def build(model: str, tools, setup: str = "single", meaning: bool | None = None):
    """Build the Stage 4 agent runner (setup='single' keeps returning a graph when called directly
    by legacy callers; use setups.build_runner for explicit Setup A/B/C runners)."""
    if setup != "single":
        import setups
        return setups.build_runner(setup, model, tools, meaning=meaning)
    TRACE.model = model
    llm = ChatOpenAI(model=model, base_url=AIGW_URL, api_key=load_key(), temperature=0,
                     timeout=120, max_retries=1)
    text = prompt.system_prompt([t.name for t in tools], meaning=meaning)
    return create_agent(llm, tools, system_prompt=text).with_config(
        recursion_limit=checks.recursion_limit())


MAX_HISTORY_TURNS = 6


async def main():
    import setups
    ap = argparse.ArgumentParser()
    ap.add_argument("-q", "--question", help="ask one question and exit")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-s", "--setup", default="single",
                    choices=("single", "router", "multi", "A", "B", "C"),
                    help="Stage 4 architecture: single (A), router (B), or multi (C)")
    ap.add_argument("-v", "--verbose", action="store_true", help="show tool calls")
    args = ap.parse_args()
    async with Client(server_transport()) as client:
        tools = await bridge.mcp_tools(client, args.verbose, TRACE.record)
        runner = setups.build_runner(args.setup, args.model, tools)
        if args.question:
            print(await runner.answer(args.question))
            return
        print(f"ATLAS TDAQ assistant, now and past ({args.model}, setup={runner.setup}). "
              "/reset clears history, /exit or Ctrl-D quits.")
        history: list[dict] = []
        while True:
            try:
                q = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if q.lower() == "/exit":
                return
            if q.lower() == "/reset":
                history.clear()
                print("(Conversation history cleared.)")
                continue
            if q:
                reply = await runner.answer(q, history=history)
                print(reply)
                if not reply.startswith("[No answer"):
                    history.extend([{"role": "user", "content": q},
                                    {"role": "assistant", "content": reply}])
                    del history[:-2 * MAX_HISTORY_TURNS]


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
