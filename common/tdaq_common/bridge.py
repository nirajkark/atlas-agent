"""Expose every tool of an MCP server as a LangChain tool."""

import json
import time

from fastmcp import Client
from langchain_core.tools import StructuredTool


async def mcp_tools(client: Client, verbose: bool = False, record=None) -> list[StructuredTool]:
    """`record(name, args, result)` is called after every tool call (for tests and traces)."""
    out = []
    for t in await client.list_tools():
        async def call(_name=t.name, **args):
            if verbose:
                print(f"   [tool] {_name}({args})")
            t0 = time.monotonic()
            r = await client.call_tool(_name, args, raise_on_error=False)
            data = r.structured_content or {"content": str(r.content)}
            if record:
                record(_name, args, data)
            if verbose:
                print(f"   [tool] {_name} answered in {time.monotonic() - t0:.1f} s")
            return json.dumps(data)
        out.append(StructuredTool.from_function(coroutine=call, name=t.name,
                   description=t.description or "", args_schema=t.input_schema))
    return out
