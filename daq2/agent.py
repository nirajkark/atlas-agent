"""DAQ-2 agent: questions about the past of ATLAS TDAQ, in plain English.

    uv run python agent.py -v -q "Was ATLAS running around 08:00 CERN time on 20 October 2025?"
Needs AIGW_API_KEY (environment, or .env here or in ../daq1) and a reachable P-BEAST.
"""

import argparse
import asyncio
import json
import os
import pathlib
import re

import openai
from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from langchain.agents import create_agent
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI

HERE = pathlib.Path(__file__).parent
AIGW_URL = "https://aigw.cern.ch/"

SYSTEM_PROMPT = """You answer questions about the PAST of the ATLAS TDAQ system from P-BEAST.

- Use a tool for every fact. Never guess, and never write example names or values.
- Times: CERN time means timezone='CERN'. If the user gives a time without a zone, ask which
  zone; do not assume one. Always state the zone (CET/CEST/UTC) next to every time.
- A value is in force at the time asked about; published_before/after only say when it was
  published. Never call the time asked about a publication time.
- Copy times exactly as the tool returns them (cern_local or utc). Never convert yourself.
- "Was X running at T?" -> get_state_at. If running=false and next_running is set, also say
  when it entered RUNNING.
- The top controller differs per partition; get_state_at knows the names. Partitions such as
  initial, initialL1CT and OLC are service partitions: RUNNING there means their services
  run, not that ATLAS takes data.
- Applications/controllers of a partition and whether any is in fault -> get_controllers_at.
- LHC beam mode, stable beams, beam energy, LHC message, fill number, luminosity, pile-up ->
  get_lhc_at (one time) or get_known_series (a period). Stable beams is the LHC beam mode,
  never the ATLAS run state.
- If you did not find something, say "I could not find it with my tools". Never say the
  archive does not contain, record or have it: you only searched part of it. (Saying the
  archive does not record the CAUSE of a change is correct.)
- Rates and dead time: get_rates_at, get_rate_statistics, get_stream_rates_at. Give the unit.
  Never say whether a value is normal, typical, high or low: the archive does not tell.
- ROS / ROL input bandwidth (MB/s), ROS request rate (Hz), and most recent LVL1 ID received ->
  get_ros_at (pass a single `metric` when only one is asked; use `ros_filter` for a specific
  ROS/subsystem like 'IBL'). Never report 4294967295 (0xFFFFFFFF) as an active LVL1 ID.
- Never give a reason WHY something happened. Report the recorded changes and say that the
  archive does not record the cause.
- If the user says CET or CEST, pass exactly that as `timezone`; do not replace it by CERN.
- You are read-only, and so is DAQ-1: nothing here can control the system. Never suggest a
  tool for controlling it.
- If a result has a `conclusion`, lead your answer with it.
- If available=false, or running/state is null, the answer is "unknown": give the reason.
  Missing data never means "not running".
- A single question may cover at most 2 hours. If window_too_large, ask for a shorter period;
  do not split it into many queries.
- Questions about now/currently: do not call a tool and do not ask for a time zone. Say that P-BEAST is an archive
  and that the current state is in IS (the DAQ-1 assistant).
- Always call the tool, even if the period looks too long: the tool refuses safely.
  When asking for a shorter period, say at most 2 hours.
- Lead with a one-sentence answer, then only relevant details.
"""


async def mcp_tools(client: Client, verbose: bool, record=None) -> list[StructuredTool]:
    """Expose every tool of the MCP server as a LangChain tool."""
    out = []
    for t in await client.list_tools():
        async def call(_name=t.name, **args):
            if verbose:
                print(f"   [tool] {_name}({args})")
            r = await client.call_tool(_name, args, raise_on_error=False)
            data = r.structured_content or {"content": str(r.content)}
            if record:
                record(_name, args, data)
            return json.dumps(data)
        out.append(StructuredTool.from_function(coroutine=call, name=t.name,
                   description=t.description or "", args_schema=t.input_schema))
    return out


def server_transport() -> PythonStdioTransport:
    """MCP stdio does not forward the environment (DAQ-1 lesson), so pass what is needed."""
    env = {k: os.environ[k] for k in ("PBEAST_URL", "PBEAST_CA_BUNDLE") if k in os.environ}
    return PythonStdioTransport(HERE / "server.py", env=env)


MAX_RETRIES = 2


def _needs_no_data(question: str, reply: str) -> bool:
    """Replies that make no claim about the archive: asking for a missing zone, or saying
    that the present is not in the archive."""
    q, r = (re.sub("[\u2010-\u2015\u202f\u00a0]", lambda m: " " if m[0] in "\u202f\u00a0" else "-",
                   x.lower()) for x in (question, reply))
    has_zone = re.search(r"\b(utc|gmt|cern|cet|cest|geneva)\b|[+-]\d\d:\d\d", q)
    asks = "?" in r or re.search(r"\b(please|need to know|specify|clarify)\b", r)
    claims = re.search(r"\b(was|were) (not )?(\*+)?(not )?running\b", r)
    if not has_zone and asks and not claims and re.search(r"time ?zone|\bzone\b|\butc\b", r):
        return True
    if re.search(r"2.hours?.{0,20}limit|limit.{0,20}2.hours?|at most 2.hours?", r) and "?" in r:
        return True
    return bool(re.search(r"\b(now|currently|current|today)\b", q)) and "daq-1" in r


CONTROL = re.compile(r"^\s*(please\s+|can you\s+|could you\s+)*"
                     r"(set|start|stop|configure|change|switch|restart|reset)\b", re.I)
CONTROL_REPLY = ("I can't control anything: this assistant only reads the P-BEAST archive, and "
                 "the DAQ-1 assistant is read-only too.")


WHY = re.compile(r"\bwhy\b|\bcause[ds]?\b|\breason\b", re.I)
CAUSAL = re.compile(r"\bbecause\b|\bdue to\b|\bcaused\b|\bas a result of\b|\bled to\b", re.I)
NO_CAUSE = "The archive records what changed, not why."

# "Not in the archive" is a claim about all of P-BEAST; a failed search only shows that the
# tools did not find it (seen on 2026-12-10 for beam mode, luminosity and fill, all archived).
OVERCLAIM = re.compile(r"archive (does not|doesn't|did not|didn't) (contain|have|hold|include|"
                       r"store)|(is|are) not (archived|stored) in|not in the archive|"
                       r"archive (has|contains) no\b|no (such |recorded )?\w+[- ]?\w* series "
                       r"(exists|in the archive)", re.I)
NOT_FOUND = ("[Note: \"not in the archive\" here only means the assistant's tools did not find "
             "it; the archive may still hold it.]")


def _server_error(e: Exception) -> bool:
    """Errors 5xx of the gateway, e.g. a malformed reply of the model (HarmonyError)."""
    return isinstance(e, openai.InternalServerError) or isinstance(
        e.__cause__, openai.InternalServerError)


async def answer(agent, question: str) -> str:
    """Run the agent; never return silently and never pass off an unqueried answer as fact."""
    messages = [{"role": "user", "content": question}]
    problem, unverified, causal, overclaim = "empty reply", None, False, None
    for _ in range(1 + MAX_RETRIES):
        try:
            out = await agent.ainvoke({"messages": messages})
        except openai.APIConnectionError:
            return "[No answer: cannot reach the LLM gateway; check the VPN.]"
        except Exception as e:
            if not _server_error(e):
                raise
            # The same request would fail the same way at temperature 0: change it.
            problem = "the model's reply could not be read (gateway error)"
            messages = [{"role": "user", "content": f"(System note: your previous reply could "
                         f"not be read. Call one tool at a time with valid JSON arguments. "
                         f"Question: {question})"}]
            continue
        last = out["messages"][-1]
        bad = getattr(last, "invalid_tool_calls", None) or []
        used = any(getattr(m, "type", None) == "tool" for m in out["messages"])
        if last.content and not bad and used and OVERCLAIM.search(last.content) and not overclaim:
            overclaim = last.content
            messages = out["messages"][:-1] + [{"role": "user", "content":
                "(System note: you said the archive does not contain something, but you only "
                "searched part of it. Check list_known_series and get_lhc_at; if still not found, "
                f"say you could not find it with your tools. Original question: {question})"}]
            continue
        if last.content and not bad and used:
            if OVERCLAIM.search(last.content):
                return f"{NOT_FOUND}\n\n{last.content}"
            if not WHY.search(question):
                return last.content
            if not CAUSAL.search(last.content):
                return f"{NO_CAUSE}\n\n{last.content}"
            problem = "the reply named a cause, but the archive records none"
            messages = out["messages"][:-1] + [{"role": "user", "content":
                f"(System note: {problem}. List only what changed and when. Do not use because, "
                f"due to, caused or reason. Original question: {question})"}]
            causal = True
            continue
        if last.content and not bad:
            unverified, problem = last.content, "answered without calling any tool"
            if CONTROL.search(question) and not used:
                return CONTROL_REPLY
            if _needs_no_data(question, last.content):
                return last.content
        else:
            problem = f"malformed tool call {bad[0].get('name')!r}" if bad else "empty reply"
        messages = out["messages"][:-1] + [{"role": "user", "content":
            f"(System note: {problem}. Call the right tool with valid JSON arguments, then "
            f"answer. Original question: {question})"}]
    if causal:
        return f"{NO_CAUSE} (The model kept naming a cause, so its reply is not shown.)"
    if unverified:
        return f"[Unverified: no P-BEAST data was queried]\n{unverified}"
    return f"[No answer: the model failed {1 + MAX_RETRIES} times ({problem}).]"


def load_key() -> str:
    if os.environ.get("AIGW_API_KEY"):
        return os.environ["AIGW_API_KEY"]
    for f in (HERE / ".env", HERE.parent / "daq1" / ".env"):
        if f.exists():
            env = dict(l.split("=", 1) for l in f.read_text().split() if "=" in l)
            if env.get("AIGW_API_KEY"):
                return env["AIGW_API_KEY"]
    raise SystemExit("AIGW_API_KEY not found (environment, daq2/.env or daq1/.env)")


def build(model: str, tools):
    llm = ChatOpenAI(model=model, base_url=AIGW_URL, api_key=load_key(), temperature=0, timeout=60,
                     max_retries=1)
    return create_agent(llm, tools, system_prompt=SYSTEM_PROMPT)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-q", "--question")
    ap.add_argument("-m", "--model", default="gpt-oss-20b")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    async with Client(server_transport()) as client:
        graph = build(args.model, await mcp_tools(client, args.verbose))
        if args.question:
            print(await answer(graph, args.question))
            return
        while True:
            try:
                q = input("\n> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if q:
                print(await answer(graph, q))


if __name__ == "__main__":
    asyncio.run(main())
