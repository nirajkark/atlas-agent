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
