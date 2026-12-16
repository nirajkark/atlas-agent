"""Expose every tool of an MCP server as a LangChain StructuredTool (DAQ-WP2)."""

from __future__ import annotations

import json
import time

from fastmcp import Client
from langchain_core.tools import StructuredTool


async def mcp_tools(client: Client, verbose: bool = False, record=None) -> list[StructuredTool]:
    """Wrap all tools from an MCP client.

    When `verbose=True`, prints each tool invocation, any backend HTTP queries returned in
    `_debug_queries` (stripped before passing JSON to the LLM), and elapsed time.
    `record(name, args, result)` is called after every tool call for traces and benchmarks.
    """
    out = []
    for t in await client.list_tools():
        def _make_call(tool_name: str):
            async def call(**args):
                if verbose:
                    print(f"   [tool] {tool_name}({args})")
                t0 = time.monotonic()
                r = await client.call_tool(tool_name, args, raise_on_error=False)
                if getattr(r, "is_error", False):
                    data = {"available": False, "reason": "tool_error", "detail": str(r.content)}
                elif r.structured_content is not None:
                    data = dict(r.structured_content) if isinstance(r.structured_content, dict) else r.structured_content
                else:
                    data = {"content": str(r.content)}

                queries = data.pop("_debug_queries", None) if isinstance(data, dict) else None
                if verbose and queries:
                    for q in queries:
                        svc = q.get("service", "http")
                        url = q.get("url", "")
                        print(f"   [{svc}] GET {url}")
                if record:
                    record(tool_name, args, data)
                if verbose:
                    print(f"   [tool] {tool_name} answered in {time.monotonic() - t0:.1f} s")
                return json.dumps(data, default=str)
            return call
        out.append(StructuredTool.from_function(
            coroutine=_make_call(t.name),
            name=t.name,
            description=t.description or "",
            args_schema=t.input_schema,
        ))
    return out
