"""Expose every tool of an MCP server as a LangChain StructuredTool with guardrail hooks."""

from __future__ import annotations

import contextvars
import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from fastmcp import Client
from langchain_core.tools import StructuredTool

from tdaq_agent.events import (
    ConsoleEventSink,
    EventSink,
    GuardrailTriggeredEvent,
    ToolFinishedEvent,
    ToolStartedEvent,
)
from tdaq_contracts import EffectClass
from tdaq_guardrails.pipeline import GuardrailPipeline
from tdaq_guardrails.types import GuardrailAction, ToolMetadata, TurnEvidence

_TURN_EVIDENCE: contextvars.ContextVar[TurnEvidence | None] = contextvars.ContextVar(
    "tdaq_agent_turn_evidence",
    default=None,
)


def bind_turn_evidence(evidence: TurnEvidence) -> contextvars.Token[TurnEvidence | None]:
    """Bind `evidence` to the current async context so tool calls accumulate per-turn facts."""
    return _TURN_EVIDENCE.set(evidence)


def reset_turn_evidence(token: contextvars.Token[TurnEvidence | None]) -> None:
    """Restore the previous turn-evidence context binding."""
    _TURN_EVIDENCE.reset(token)


def current_turn_evidence() -> TurnEvidence | None:
    """Return the active `TurnEvidence` for this async context, or `None` outside a turn."""
    return _TURN_EVIDENCE.get()


def _extract_bool_attr(obj: Any, snake_name: str, camel_name: str) -> bool | None:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        val = obj.get(camel_name)
        if val is None:
            val = obj.get(snake_name)
    else:
        # Prefer MCP SDK v2 snake_case attributes to avoid FastMCPDeprecationWarning.
        val = getattr(obj, snake_name, None)
        if val is None:
            val = getattr(obj, camel_name, None)
    return val if isinstance(val, bool) else None


def _extract_effect(tool_obj: Any) -> EffectClass | None:
    meta = getattr(tool_obj, "meta", None)
    if meta is None:
        meta = getattr(tool_obj, "_meta", None)
    if not isinstance(meta, Mapping):
        return None
    raw = meta.get("tdaq_effect")
    if isinstance(raw, EffectClass):
        return raw
    if isinstance(raw, str):
        try:
            return EffectClass(raw)
        except ValueError:
            return None
    return None


def _extract_tool_metadata(tool_obj: Any, exposed_name: str) -> ToolMetadata:
    ann = getattr(tool_obj, "annotations", None)
    schema = getattr(tool_obj, "input_schema", None)
    if schema is None:
        schema = getattr(tool_obj, "inputSchema", None)
    return ToolMetadata(
        name=exposed_name,
        read_only_hint=_extract_bool_attr(ann, "read_only_hint", "readOnlyHint"),
        destructive_hint=_extract_bool_attr(ann, "destructive_hint", "destructiveHint"),
        effect=_extract_effect(tool_obj),
        input_schema=dict(schema) if isinstance(schema, Mapping) else None,
    )


async def mcp_tools(
    client: Client,
    verbose: bool = False,
    record: Callable[[str, dict[str, Any], Any], None] | None = None,
    tool_prefix: str = "",
    on_event: EventSink | None = None,
    *,
    guardrails: GuardrailPipeline | None = None,
) -> list[StructuredTool]:
    """Wrap all tools from an MCP client as LangChain `StructuredTool`s.

    When `tool_prefix` is non-empty, each tool is exposed as `f"{tool_prefix}__{t.name}"`
    while still invoking the raw tool name on the underlying MCP client.
    When `guardrails` is provided, runs Stage 2 (`PRE_TOOL`) before invoking MCP and
    Stage 3B (`POST_TOOL` provenance capture + DATA_ONLY spotlighting) on the returned payload.
    """
    sink: EventSink | None = (
        on_event if on_event is not None else (ConsoleEventSink() if verbose else None)
    )
    out: list[StructuredTool] = []
    for t in await client.list_tools():
        raw_name = t.name
        exposed_name = f"{tool_prefix}__{raw_name}" if tool_prefix else raw_name
        metadata = _extract_tool_metadata(t, exposed_name)

        def _make_call(
            mcp_name: str,
            display_name: str,
            tool_meta: ToolMetadata,
        ) -> Callable[..., Any]:
            async def call(**args: Any) -> str:
                if sink is not None:
                    sink(ToolStartedEvent(tool=display_name, args=dict(args)))
                t0 = time.monotonic()
                evidence = current_turn_evidence()
                if evidence is None:
                    evidence = TurnEvidence()

                if guardrails is not None:
                    pre_verdict = guardrails.check_tool_call(
                        display_name,
                        args,
                        tool_meta,
                        evidence,
                    )
                    if sink is not None:
                        for finding in pre_verdict.findings:
                            sink(
                                GuardrailTriggeredEvent(
                                    check=finding.check,
                                    detail=finding.detail,
                                    stage=finding.stage.value,
                                    tier=finding.tier,
                                    failure_class=finding.failure_class.value,
                                    action=finding.action.value,
                                    shadow=finding.shadow,
                                )
                            )
                    if pre_verdict.action == GuardrailAction.BLOCK:
                        blocked_data: dict[str, Any] = {
                            "available": False,
                            "reason": "guardrail_blocked",
                            "detail": pre_verdict.reply_override
                            or "Tool call blocked by guardrail.",
                        }
                        if record:
                            record(display_name, args, blocked_data)
                        if sink is not None:
                            sink(
                                ToolFinishedEvent(
                                    tool=display_name,
                                    args=dict(args),
                                    seconds=time.monotonic() - t0,
                                    available=False,
                                    queries=[],
                                )
                            )
                        return json.dumps(blocked_data, default=str)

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

                if guardrails is not None:
                    post_verdict = guardrails.check_tool_result(
                        display_name,
                        args,
                        data,
                        evidence,
                    )
                    sanitized = post_verdict.sanitized_payload
                    if isinstance(sanitized, str):
                        return sanitized
                    return json.dumps(sanitized, default=str)

                return json.dumps(data, default=str)

            return call

        schema = getattr(t, "input_schema", None)
        if schema is None:
            schema = getattr(t, "inputSchema", None)
        out.append(
            StructuredTool.from_function(
                coroutine=_make_call(raw_name, exposed_name, metadata),
                name=exposed_name,
                description=t.description or "",
                args_schema=schema,
            )
        )
    return out


__all__ = [
    "bind_turn_evidence",
    "current_turn_evidence",
    "mcp_tools",
    "reset_turn_evidence",
]
