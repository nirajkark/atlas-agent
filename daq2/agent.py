"""DAQ-2 agent: questions about the past of ATLAS TDAQ, in plain English.

    uv run python agent.py -v -q "Was ATLAS running around 08:00 CERN time on 20 October 2025?"
Needs AIGW_API_KEY (environment, or .env here or in ../daq1) and a reachable P-BEAST.
"""

import argparse
import asyncio
import json
import os
import pathlib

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
- Copy times exactly as the tool returns them (cern_local or utc). Never convert yourself.
- "Was X running at T?" -> get_state_at. If running=false and next_running is set, also say
  when it entered RUNNING.
- If available=false, or running/state is null, the answer is "unknown": give the reason.
  Missing data never means "not running".
- A single question may cover at most 2 hours. If window_too_large, ask for a shorter period;
  do not split it into many queries.
- You cannot see the present; current state is in IS (DAQ-1).
- Lead with a one-sentence answer, then only relevant details.
"""


async def mcp_tools(client: Client, verbose: bool) -> list[StructuredTool]:
    """Expose every tool of the MCP server as a LangChain tool."""
    out = []
    for t in await client.list_tools():
        async def call(_name=t.name, **args):
            if verbose:
                print(f"   [tool] {_name}({args})")
            r = await client.call_tool(_name, args, raise_on_error=False)
            return json.dumps(r.structured_content or {"content": str(r.content)})
        out.append(StructuredTool.from_function(coroutine=call, name=t.name,
                   description=t.description or "", args_schema=t.input_schema))
    return out


def server_transport() -> PythonStdioTransport:
    """MCP stdio does not forward the environment (DAQ-1 lesson), so pass what is needed."""
    env = {k: os.environ[k] for k in ("PBEAST_URL", "PBEAST_CA_BUNDLE") if k in os.environ}
    return PythonStdioTransport(HERE / "server.py", env=env)


MAX_RETRIES = 2


async def answer(agent, question: str) -> str:
    """Run the agent; never return silently and never pass off an unqueried answer as fact."""
    messages = [{"role": "user", "content": question}]
    problem, unverified = "empty reply", None
    for _ in range(1 + MAX_RETRIES):
        out = await agent.ainvoke({"messages": messages})
        last = out["messages"][-1]
        bad = getattr(last, "invalid_tool_calls", None) or []
        used = any(getattr(m, "type", None) == "tool" for m in out["messages"])
        if last.content and not bad and used:
            return last.content
        if last.content and not bad:
            unverified, problem = last.content, "answered without calling any tool"
            if "?" in last.content and "zone" in last.content.lower():
                return last.content            # asking which time zone is meant needs no data
        else:
            problem = f"malformed tool call {bad[0].get('name')!r}" if bad else "empty reply"
        messages = out["messages"][:-1] + [{"role": "user", "content":
            f"(System note: {problem}. Call the right tool with valid JSON arguments, then "
            f"answer. Original question: {question})"}]
    if unverified:
        return f"[Unverified: no P-BEAST data was queried]\n{unverified}"
    return f"[No answer: the model failed {1 + MAX_RETRIES} times ({problem}).]"
