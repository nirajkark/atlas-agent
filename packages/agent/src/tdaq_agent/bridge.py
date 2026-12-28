"""Expose every tool of an MCP server as a LangChain StructuredTool."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from fastmcp import Client
from langchain_core.tools import StructuredTool


async def mcp_tools(
    client: Client,
    verbose: bool = False,
    record: Callable[[str, dict[str, Any], Any], None] | None = None,
    tool_prefix: str = "",
) -> list[StructuredTool]:
    """Wrap all tools from an MCP client as LangChain `StructuredTool`s.

    When `tool_prefix` is non-empty, each tool is exposed as `f"{tool_prefix}__{t.name}"`
    while still invoking the raw tool name on the underlying MCP client.
    When `verbose=True`, prints each tool invocation, any backend HTTP queries returned in
    `_debug_queries` (stripped before passing JSON to the LLM), and elapsed time.
    `record(name, args, result)` is called after every tool call for traces and benchmarks.
    """
    out: list[StructuredTool] = []
    for t in await client.list_tools():
        raw_name = t.name
        exposed_name = f"{tool_prefix}__{raw_name}" if tool_prefix else raw_name

        def _make_call(mcp_name: str, display_name: str):
            async def call(**args):
                if verbose:
                    print(f"   [tool] {display_name}({args})")
                t0 = time.monotonic()
                r = await client.call_tool(mcp_name, args, raise_on_error=False)
                if getattr(r, "is_error", False):
                    data: Any = {
                        "available": False,
                        "reason": "tool_error",
                        "detail": str(r.content),
                    }
                elif r.structured_content is not None:
                    data = (
                        dict(r.structured_content)
                        if isinstance(r.structured_content, dict)
                        else r.structured_content
                    )
                else:
                    data = {"content": str(r.content)}

                queries = data.pop("_debug_queries", None) if isinstance(data, dict) else None
                if verbose and queries:
                    for q in queries:
                        svc = q.get("service", "http")
                        url = q.get("url", "")
                        print(f"   [{svc}] GET {url}")
                if record:
                    record(display_name, args, data)
                if verbose:
                    print(f"   [tool] {display_name} answered in {time.monotonic() - t0:.1f} s")
                return json.dumps(data, default=str)

            return call

        out.append(
            StructuredTool.from_function(
                coroutine=_make_call(raw_name, exposed_name),
                name=exposed_name,
                description=t.description or "",
                args_schema=t.input_schema,
            )
        )
    return out
