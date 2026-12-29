"""Shared answer loop and LLM instrumentation for TDAQ agents.

Responsibilities:
- Catch an accidentally pasted table with no question and ask what to check.
- Run optional service-specific pre-LLM gates (such as missing-timezone enforcement).
- Log the UTC + CERN timestamp of every LLM request when verbose (`-v`).
- Let replies that need no data (greetings, tool help, clarifying questions, read-only refusals)
  through without forcing a tool call.
- Retry once more when a reply asserts TDAQ telemetry without having called any tool, and mark it
  as unverified if it does so again.
- Retry malformed tool calls, empty replies, and gateway 5xx errors while preserving prior history.
- Mark numbers, IDs, dates, times, states, and booleans unsupported by tool results (grounding;
  report only, never rewritten), optionally including `prior_tool_results` for archive follow-ups.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import openai
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.errors import GraphRecursionError

from tdaq_agent.events import (
    ConsoleEventSink,
    EventSink,
    GuardrailTriggeredEvent,
    LlmRequestEvent,
    TurnCompletedEvent,
    TurnEvent,
)
from tdaq_contracts import describe
from tdaq_guardrails import freshness, grounding, input_gates, text_hygiene

MAX_RETRIES = 2
MAX_STEPS = 12
CHECK_PREFIX = "[Check:"


def should_save_to_history(reply: str) -> bool:
    """True when an assistant reply is safe to store in conversation history."""
    if not reply or not reply.strip():
        return False
    if reply.startswith(("[No answer", "[Unverified")):
        return False
    return CHECK_PREFIX not in reply


class VerboseLLMCallback(BaseCallbackHandler):
    """Emit an `LlmRequestEvent` on every LLM request (defaults to `ConsoleEventSink`)."""

    def __init__(self, model: str, on_event: EventSink | None = None):
        self.model = model
        self._on_event: EventSink = on_event if on_event is not None else ConsoleEventSink()

    def on_chat_model_start(self, serialized, messages, **kwargs):
        now_utc = datetime.now(UTC)
        desc = describe(now_utc)
        iso_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        self._on_event(
            LlmRequestEvent(
                timestamp_utc=iso_utc,
                cern_local=desc["cern_local"],
                model=self.model,
            )
        )


@dataclass
class Policy:
    """Service-specific settings of the answer loop."""

    source: str
    no_tool_hint: str
    malformed_hint: str = "Call the right tool with valid JSON arguments, then answer."
    grounding: str = "mark"  # "off" or "mark"
    max_retries: int = MAX_RETRIES
    pre_check: Callable[[str, Sequence[dict]], tuple[str, str] | None] | None = None
    ground_with_prior: bool = False


@dataclass
class Result:
    """Structured outcome of a single agent turn."""

    text: str
    checks: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)


def recursion_limit(steps: int = MAX_STEPS) -> int:
    """LangGraph counts model and tool nodes: two per tool call, plus the final reply."""
    return 2 * steps + 1


def _server_error(e: Exception) -> bool:
    return isinstance(e, openai.InternalServerError) or isinstance(
        e.__cause__, openai.InternalServerError
    )


def _tool_texts(messages) -> list[str]:
    return [str(m.content) for m in messages if getattr(m, "type", None) == "tool"]


def _parse_tool_dicts(texts: Sequence[str]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for raw in texts:
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
    return parsed


def _ground(
    text: str,
    question: str,
    messages,
    policy: Policy,
    res: Result,
    *,
    prior_tool_results: Sequence[object] | None = None,
    on_event: EventSink | None = None,
) -> str:
    if policy.grounding == "off":
        return text
    sources = grounding.sources_of(
        question,
        _tool_texts(messages),
        prior_tool_results=prior_tool_results if policy.ground_with_prior else None,
    )
    bad = grounding.ungrounded(text, sources)
    if not bad:
        return text
    res.ungrounded = bad
    res.checks.append("ungrounded")
    detail = ", ".join(dict.fromkeys(bad))
    if on_event is not None:
        on_event(GuardrailTriggeredEvent(check="ungrounded", detail=detail))
    return f"{text}\n\n{CHECK_PREFIX} not found in the tool results, verify before use: {detail}]"


def _is_tool_msg(msg) -> bool:
    if isinstance(msg, dict):
        return msg.get("role") == "tool"
    return getattr(msg, "type", None) == "tool"


def _is_ai_with_tool_calls(msg) -> bool:
    if isinstance(msg, dict):
        return msg.get("role") == "assistant" and bool(
            msg.get("tool_calls") or msg.get("invalid_tool_calls")
        )
    return getattr(msg, "type", None) == "ai" and bool(
        getattr(msg, "tool_calls", None) or getattr(msg, "invalid_tool_calls", None)
    )


def _retry_messages(msgs, note: str, min_len: int = 0) -> list:
    trimmed = list(msgs[:-1]) if len(msgs) > min_len else list(msgs[:min_len])
    while len(trimmed) > min_len:
        if _is_tool_msg(trimmed[-1]) or _is_ai_with_tool_calls(trimmed[-1]):
            trimmed.pop()
        else:
            break
    return trimmed + [{"role": "user", "content": note}]


async def run(
    agent,
    question: str,
    policy: Policy,
    history: list[dict] | None = None,
    *,
    prior_tool_results: Sequence[object] | None = None,
    on_event: EventSink | None = None,
) -> Result:
    """Execute one guarded agent turn with retries, freshness checks, and Typed Grounding v2."""

    def _emit(event: TurnEvent) -> None:
        if on_event is not None:
            on_event(event)

    def _finish(result: Result) -> Result:
        _emit(
            TurnCompletedEvent(
                checks=list(result.checks),
                ungrounded=list(result.ungrounded),
            )
        )
        return result

    question = text_hygiene.normalize_user_text(question)
    res = Result("")
    if input_gates.is_pasted_table(question):
        res.checks.append("table_paste")
        res.text = input_gates.TABLE_PASTE_REPLY
        _emit(GuardrailTriggeredEvent(check="table_paste", detail=res.text))
        return _finish(res)

    prior = list(history or [])
    if policy.pre_check is not None:
        hit = policy.pre_check(question, prior)
        if hit is not None:
            check_name, reply_text = hit
            res.checks.append(check_name)
            res.text = reply_text
            _emit(GuardrailTriggeredEvent(check=check_name, detail=reply_text))
            return _finish(res)

    messages: list[Any] = [*prior, {"role": "user", "content": question}]
    problem = "empty reply"
    last_kind = "failed"  # "failed" | "unverified"
    last_unverified = ""

    for _ in range(1 + policy.max_retries):
        try:
            out = await agent.ainvoke({"messages": messages})
        except openai.APITimeoutError:
            res.checks.append("timeout")
            res.text = (
                "[No answer: the LLM gateway timed out; please retry or ask a narrower question.]"
            )
            _emit(GuardrailTriggeredEvent(check="timeout", detail=res.text))
            return _finish(res)
        except openai.APIConnectionError:
            res.checks.append("connection_error")
            res.text = "[No answer: cannot reach the LLM gateway; check the VPN.]"
            _emit(GuardrailTriggeredEvent(check="connection_error", detail=res.text))
            return _finish(res)
        except GraphRecursionError:
            res.checks.append("step_limit")
            res.text = (
                f"[No answer: the step limit ({MAX_STEPS} tool calls) was reached. "
                "Ask a narrower question.]"
            )
            _emit(GuardrailTriggeredEvent(check="step_limit", detail=res.text))
            return _finish(res)
        except Exception as e:
            if not _server_error(e):
                raise
            res.checks.append("gateway_error")
            problem = "the model's reply could not be read (gateway error)"
            last_kind = "failed"
            _emit(GuardrailTriggeredEvent(check="gateway_error", detail=problem))
            messages = [
                *prior,
                {
                    "role": "user",
                    "content": (
                        "(System note: your previous reply could not be read. "
                        "Call one tool at a time with valid JSON arguments. "
                        f"Question: {question})"
                    ),
                },
            ]
            continue

        msgs = out["messages"]
        last = msgs[-1]
        bad = getattr(last, "invalid_tool_calls", None) or []
        # Tool calls made during THIS turn (after any prior history messages).
        turn_msgs = msgs[len(prior) :]
        turn_tool_texts = _tool_texts(turn_msgs)
        used = bool(turn_tool_texts)
        content = last.content if isinstance(last.content, str) else str(last.content or "")
        content = freshness.strip_live_snapshot(content)

        if content and not bad and used:
            res.tool_results = _parse_tool_dicts(turn_tool_texts)
            res.text = _ground(
                content,
                question,
                turn_msgs,
                policy,
                res,
                prior_tool_results=prior_tool_results,
                on_event=on_event,
            )
            return _finish(res)

        if content and not bad:
            if not freshness.has_telemetry_claim(content):
                res.text = content  # needs no data: greeting, help, question back, refusal
                return _finish(res)
            last_unverified, problem = content, "stated telemetry without calling any tool"
            last_kind = "unverified"
            res.checks.append("no_tool")
            _emit(GuardrailTriggeredEvent(check="no_tool", detail=problem))
            hint = policy.no_tool_hint
        else:
            problem = (
                f"malformed tool call {bad[0].get('name')!r} with args {bad[0].get('args')!r}"
                if bad
                else "empty reply"
            )
            last_kind = "failed"
            check_name = "malformed" if bad else "empty"
            res.checks.append(check_name)
            _emit(GuardrailTriggeredEvent(check=check_name, detail=problem))
            hint = policy.malformed_hint

        messages = _retry_messages(
            msgs,
            f"(System note: {problem}. {hint} Original question: {question})",
            min_len=len(prior),
        )

    if last_kind == "unverified":
        res.text = f"[Unverified: no {policy.source} data was queried]\n{last_unverified}"
    else:
        res.text = (
            f"[No answer: the model failed {1 + policy.max_retries} times ({problem}). "
            "Please retry.]"
        )
    return _finish(res)
