"""Shared answer loop and LLM instrumentation for DAQ agents.

Responsibilities:
- Catch an accidentally pasted table with no question and ask what to check (CERN testing point).
- Log the UTC + CERN timestamp of every LLM request when verbose (`-v`).
- Let replies that need no data (greetings, questions about the tools, a question back to the user,
  "I am read-only") through without forcing a tool call.
- Ask the model once more when a reply states telemetry (a run state, a run number, a rate)
  without having called any tool, and mark it as unverified if it does so again.
- Retry malformed tool calls, empty replies and gateway 5xx errors.
- Mark numbers and times that no tool result supports (grounding; report only, never rewritten).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re

from langchain_core.callbacks import BaseCallbackHandler
import openai
from langgraph.errors import GraphRecursionError

from . import grounding, tdaq, validation

MAX_RETRIES = 2
MAX_STEPS = 12

TABLE_PASTE_REPLY = (
    "It looks like you pasted a table or terminal output without a question. "
    "What would you like me to check?"
)
CHECK_PREFIX = "[Check:"

# A statement of TDAQ telemetry: a reply that makes one must rest on a tool call.
_TELEMETRY_CLAIM = re.compile(
    r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:not\s+)?(?:\*+)?(?:running|configured|"
    r"connected|initial|stopped|in\s+(?:RUNNING|INITIAL|CONFIGURED|CONNECTED|NONE|fault))\b"
    r"|\brun\s*(?:number|#)\s*\d+\b"
    r"|\b\d+(?:\.\d+)?\s*(?:hz|khz|mhz|gb/s|mb/s|b/s|gev)\b",
    re.I,
)


class VerboseLLMCallback(BaseCallbackHandler):
    """Print the exact UTC + CERN timestamp of every LLM request for AI Gateway log matching."""

    def __init__(self, model: str):
        self.model = model

    def on_chat_model_start(self, serialized, messages, **kwargs):
        now_utc = datetime.now(timezone.utc)
        desc = tdaq.describe(now_utc)
        iso_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"   [llm] {iso_utc} ({desc['cern_local']}) request -> model={self.model}")


@dataclass
class Policy:
    """Service-specific settings of the answer loop."""
    source: str
    no_tool_hint: str
    malformed_hint: str = "Call the right tool with valid JSON arguments, then answer."
    grounding: str = "mark"                       # "off" or "mark"
    max_retries: int = MAX_RETRIES


@dataclass
class Result:
    text: str
    checks: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)


def recursion_limit(steps: int = MAX_STEPS) -> int:
    """LangGraph counts model and tool nodes: two per tool call, plus the final reply."""
    return 2 * steps + 1


def _server_error(e: Exception) -> bool:
    return isinstance(e, openai.InternalServerError) or isinstance(
        e.__cause__, openai.InternalServerError)


def _tool_texts(messages) -> list[str]:
    return [str(m.content) for m in messages if getattr(m, "type", None) == "tool"]


def _ground(text: str, question: str, messages, policy: Policy, res: Result) -> str:
    if policy.grounding == "off":
        return text
    sources = grounding.sources_of(question, _tool_texts(messages))
    bad = grounding.ungrounded(text, sources)
    if not bad:
        return text
    res.ungrounded = bad
    res.checks.append("ungrounded")
    return (f"{text}\n\n{CHECK_PREFIX} not found in the tool results, verify before use: "
            f"{', '.join(dict.fromkeys(bad))}]")


def _retry_messages(msgs, note: str) -> list:
    trimmed = list(msgs[:-1])
    while trimmed and getattr(trimmed[-1], "type", None) == "tool":
        trimmed.pop()
    return trimmed + [{"role": "user", "content": note}]


async def run(agent, question: str, policy: Policy,
              history: list[dict] | None = None) -> Result:
    res = Result("")
    if validation.is_pasted_table(question):
        res.checks.append("table_paste")
        res.text = TABLE_PASTE_REPLY
        return res

    prior = list(history or [])
    messages = [*prior, {"role": "user", "content": question}]
    problem = "empty reply"
    last_kind = "failed"         # "failed" | "unverified"
    last_unverified = ""

    for _ in range(1 + policy.max_retries):
        try:
            out = await agent.ainvoke({"messages": messages})
        except openai.APITimeoutError:
            res.checks.append("timeout")
            res.text = "[No answer: the LLM gateway timed out; please retry or ask a narrower question.]"
            return res
        except openai.APIConnectionError:
            res.text = "[No answer: cannot reach the LLM gateway; check the VPN.]"
            return res
        except GraphRecursionError:
            res.checks.append("step_limit")
            res.text = (f"[No answer: the step limit ({MAX_STEPS} tool calls) was reached. "
                        "Ask a narrower question.]")
            return res
        except Exception as e:
            if not _server_error(e):
                raise
            res.checks.append("gateway_error")
            problem = "the model's reply could not be read (gateway error)"
            last_kind = "failed"
            messages = [{"role": "user", "content": (
                "(System note: your previous reply could not be read. Call one tool at a time "
                f"with valid JSON arguments. Question: {question})"
            )}]
            continue

        msgs = out["messages"]
        last = msgs[-1]
        bad = getattr(last, "invalid_tool_calls", None) or []
        # Tool calls made during THIS turn (after any prior history messages).
        turn_msgs = msgs[len(prior):]
        used = any(getattr(m, "type", None) == "tool" for m in turn_msgs)
        content = last.content if isinstance(last.content, str) else str(last.content or "")

        if content and not bad and used:
            res.text = _ground(content, question, turn_msgs, policy, res)
            return res

        if content and not bad:
            if not _TELEMETRY_CLAIM.search(content):
                res.text = content          # needs no data: greeting, help, question back, refusal
                return res
            last_unverified, problem = content, "stated telemetry without calling any tool"
            last_kind = "unverified"
            res.checks.append("no_tool")
            hint = policy.no_tool_hint
        else:
            problem = (f"malformed tool call {bad[0].get('name')!r} with args "
                       f"{bad[0].get('args')!r}" if bad else "empty reply")
            last_kind = "failed"
            res.checks.append("malformed" if bad else "empty")
            hint = policy.malformed_hint

        messages = _retry_messages(
            msgs, f"(System note: {problem}. {hint} Original question: {question})")

    if last_kind == "unverified":
        res.text = f"[Unverified: no {policy.source} data was queried]\n{last_unverified}"
    else:
        res.text = (f"[No answer: the model failed {1 + policy.max_retries} times ({problem}). "
                    "Please retry.]")
    return res
