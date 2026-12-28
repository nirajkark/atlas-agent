"""Expose every tool of an MCP server as a LangChain StructuredTool."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from fastmcp import Client
from langchain_core.tools import StructuredTool

from tdaq_agent.events import (
    ConsoleEventSink,
    EventSink,
    ToolFinishedEvent,
    ToolStartedEvent,
)


async def mcp_tools(
    client: Client,
    verbose: bool = False,
    record: Callable[[str, dict[str, Any], Any], None] | None = None,
    tool_prefix: str = "",
    on_event: EventSink | None = None,
) -> list[StructuredTool]:
    """Wrap all tools from an MCP client as LangChain `StructuredTool`s.

    When `tool_prefix` is non-empty, each tool is exposed as `f"{tool_prefix}__{t.name}"`
    while still invoking the raw tool name on the underlying MCP client.
    Structured `ToolStartedEvent` and `ToolFinishedEvent` (including popped `_debug_queries`)
    are emitted to `on_event`, defaulting to `ConsoleEventSink()` when `verbose=True` and
    `on_event is None`.
    `record(name, args, result)` is called after every tool call for traces and benchmarks.
    """
    sink: EventSink | None = (
        on_event if on_event is not None else (ConsoleEventSink() if verbose else None)
    )
    out: list[StructuredTool] = []
    for t in await client.list_tools():
        raw_name = t.name
        exposed_name = f"{tool_prefix}__{raw_name}" if tool_prefix else raw_name

        def _make_call(mcp_name: str, display_name: str) -> Callable[..., Any]:
            async def call(**args: Any) -> str:
                if sink is not None:
                    sink(ToolStartedEvent(tool=display_name, args=dict(args)))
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

                raw_queries = data.pop("_debug_queries", None) if isinstance(data, dict) else None
                queries: list[dict[str, str]] = (
                    [
                        {str(k): str(v) for k, v in q.items()}
                        for q in raw_queries
                        if isinstance(q, dict)
                    ]
                    if isinstance(raw_queries, list)
                    else []
                )
                if record:
                    record(display_name, args, data)
                if sink is not None:
                    raw_avail = data.get("available") if isinstance(data, dict) else None
                    sink(
                        ToolFinishedEvent(
                            tool=display_name,
                            args=dict(args),
                            seconds=time.monotonic() - t0,
                            available=raw_avail if isinstance(raw_avail, bool) else None,
                            queries=queries,
                        )
                    )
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
