"""Shared answer loop and LLM instrumentation for DAQ agents (DAQ-WP2).

Responsibilities:
- Refuse write/control requests immediately (0 tool calls).
- Catch accidentally pasted tables with no question and ask the user what they want to check.
- Log exact UTC + CERN timestamps on every LLM request when verbose (`-v`) is enabled.
- Allow legitimate non-telemetry replies (tool explanations, greetings, clarification questions
  asking for a missing partition/server/time zone) without forcing dummy tool calls.
- Retry malformed tool calls, empty replies, or 5xx gateway errors cleanly.
- Optionally verify numbers and time zones against raw tool outputs (grounding).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import re
from typing import Callable

from langchain_core.callbacks import BaseCallbackHandler
import openai
from langgraph.errors import GraphRecursionError

from . import grounding, tdaq, validation

MAX_RETRIES = 2
MAX_STEPS = 12

WHY = re.compile(r"\bwhy\b|\bcause[ds]?\b|\breason\b", re.I)
CAUSAL = re.compile(
    r"\bbecause\b|\bdue to\b|\bcaused\b|\bcausing\b|\bas a result of\b|"
    r"\bled to\b|\btriggered by\b|\bresult(ed|ing)? in\b|\bresponsible for\b|\broot cause\b",
    re.I,
)
CAUSAL_NEGATION = re.compile(
    r"\b(?:cannot|can't|could not|unable to|do(?:es)? not|did not|didn't|never)\s+"
    r"(?:say|tell|determine|show|record|explain|know|state|confirm)\s+"
    r"(?:what\s+)?(?:caused|the\s+root\s+cause|why)\b"
    r"|\bno\s+(?:root\s+)?cause\s+(?:is\s+)?(?:recorded|known|shown|given)\b"
    r"|\bnot\s+evidence\s+that\b",
    re.I,
)
NO_CAUSE = "The archive records what changed, not why."
OVERCLAIM = re.compile(
    r"archive (does not|doesn't|did not|didn't) (contain|have|hold|include|store)|"
    r"(is|are) not (archived|stored) in|not in the archive|"
    r"archive (has|contains) no\b|no (such |recorded )?\w+[- ]?\w* series (exists|in the archive)",
    re.I,
)
NOT_FOUND = (
    '[Note: "not in the archive" here only means the assistant\'s tools did not find '
    "it; the archive may still hold it.]"
)
CONTROL = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+|would you\s+)*"
    r"(?:set|start|stop|configure|unconfigure|change|switch|restart|reset|"
    r"disable|enable|clear|kill|abort|shutdown|shut\s+down|pause|resume)\b"
    r"(?!\s+(?:by\s+\w+ing|of\b|whether\b|if\b|to\s+me\b))",
    re.I,
)
TABLE_PASTE_REPLY = (
    "It looks like you pasted a table or terminal output without a question. "
    "What would you like me to check?"
)
CHECK_PREFIX = "[Check:"

# Factual claims about TDAQ telemetry that must NEVER pass without a tool call.
_TELEMETRY_CLAIM = re.compile(
    r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:not\s+)?(?:\*+)?(?:running|configured|"
    r"connected|initial|stopped|in\s+(?:RUNNING|INITIAL|CONFIGURED|CONNECTED|NONE|fault))\b"
    r"|\brun\s*(?:number|#)\s*\d+\b"
    r"|\b\d+(?:\.\d+)?\s*(?:hz|khz|mhz|gb/s|mb/s|b/s|gev)\b",
    re.I,
)
_CLARIFICATION = re.compile(
    r"\?|please\s+(?:specify|provide|tell|clarify|confirm|let me know)|"
    r"which\s+(?:partition|server|time ?zone|class|window)|"
    r"need\s+to\s+know\s+(?:which|the|what)",
    re.I,
)
_OUT_OF_SCOPE_SERVICE = re.compile(
    r"\b(?:does not record|not recorded|not published|not stored|cannot advise|cannot determine|"
    r"not available in (?:IS|P-BEAST)|requires?\s+(?:ERS|PMG|OKS|Configuration|Access Manager|"
    r"Run Control logs))\b",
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
    """Service-specific answer checks."""
    source: str
    no_tool_hint: str
    control_reply: str
    malformed_hint: str = "Call the right tool with valid JSON arguments, then answer."
    no_data_ok: Callable[[str, str], bool] = lambda q, r: False
    overclaim: bool = False
    overclaim_hint: str = ""
    why: bool = False
    grounding: str = "mark"                       # "off" or "mark"
    max_retries: int = MAX_RETRIES


@dataclass
class Result:
    text: str
    checks: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)
    zone_fixes: list[str] = field(default_factory=list)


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
    text, fixed = grounding.repair_zones(text, sources)
    if fixed:
        res.checks.append("zone_fixed")
        res.zone_fixes = fixed
    bad = grounding.ungrounded(text, sources)
    if not bad:
        return text
    res.ungrounded = bad
    res.checks.append("ungrounded")
    return (f"{text}\n\n{CHECK_PREFIX} not found in the tool results, verify before use: "
            f"{', '.join(dict.fromkeys(bad))}]")


def _has_speculative_cause(text: str) -> bool:
    cleaned = CAUSAL_NEGATION.sub(" ", text)
    return bool(CAUSAL.search(cleaned))


def _retry_messages(msgs, note: str) -> list:
    trimmed = list(msgs[:-1])
    while trimmed and getattr(trimmed[-1], "type", None) == "tool":
        trimmed.pop()
    return trimmed + [{"role": "user", "content": note}]


def _allow_without_tools(question: str, reply: str, policy: Policy) -> bool:
    """True when replying without calling a tool is legitimate (never for telemetry claims)."""
    if policy.no_data_ok(question, reply):
        return True
    if _TELEMETRY_CLAIM.search(reply):
        return False
    if validation.is_tool_meta_question(question):
        return True
    if validation.is_greeting_or_chitchat(question):
        return True
    if _CLARIFICATION.search(reply):
        return True
    if _OUT_OF_SCOPE_SERVICE.search(reply):
        return True
    return False


async def run(agent, question: str, policy: Policy,
              history: list[dict] | None = None) -> Result:
    res = Result("")
    if CONTROL.search(question):
        res.checks.append("control")
        res.text = policy.control_reply
        return res
    if validation.is_pasted_table(question):
        res.checks.append("table_paste")
        res.text = TABLE_PASTE_REPLY
        return res

    prior = list(history or [])
    messages = [*prior, {"role": "user", "content": question}]
    problem = "empty reply"
    last_kind = "failed"         # "failed" | "unverified" | "causal"
    last_unverified = ""
    overclaim_retried = False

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
        # Check tool calls made during THIS turn (after any prior history messages).
        turn_msgs = msgs[len(prior):]
        used = any(getattr(m, "type", None) == "tool" for m in turn_msgs)
        content = last.content if isinstance(last.content, str) else str(last.content or "")

        if content and not bad and used:
            if policy.overclaim and OVERCLAIM.search(content) and not overclaim_retried:
                overclaim_retried = True
                last_kind = "failed"
                res.checks.append("overclaim")
                messages = _retry_messages(
                    msgs, f"(System note: {policy.overclaim_hint} Original question: {question})")
                continue
            prefix = f"{NOT_FOUND}\n\n" if (policy.overclaim and OVERCLAIM.search(content)) else ""
            if not policy.why or not WHY.search(question):
                res.text = prefix + _ground(content, question, turn_msgs, policy, res)
                return res
            if not _has_speculative_cause(content):
                res.text = prefix + f"{NO_CAUSE}\n\n" + _ground(content, question, turn_msgs, policy, res)
                return res
            res.checks.append("cause")
            problem = "the reply named a cause, but the archive records none"
            last_kind = "causal"
            messages = _retry_messages(
                msgs,
                f"(System note: {problem}. List only what changed and when. Do not use because, "
                f"due to, caused, causing, triggered by, resulted in, root cause or reason. "
                f"Original question: {question})",
            )
            continue

        if content and not bad:
            if _allow_without_tools(question, content, policy):
                res.text = content
                return res
            last_unverified, problem = content, "answered without calling any tool"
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

    if last_kind == "causal":
        res.text = f"{NO_CAUSE} (The model kept naming a cause, so its reply is not shown.)"
    elif last_kind == "unverified":
        res.text = f"[Unverified: no {policy.source} data was queried]\n{last_unverified}"
    else:
        res.text = (f"[No answer: the model failed {1 + policy.max_retries} times ({problem}). "
                    "Please retry.]")
    return res
