"""The answer loop shared by both assistants: run the agent, check the reply, retry or mark it.

Checks, in order:
- gateway errors (5xx): retried with a changed request (the same one fails the same way);
- malformed tool calls and empty replies: the bad turn is dropped and the model told why;
- no tool used: retried; if it persists the reply is marked [Unverified ...];
- overclaim ("not in the archive"): retried once, then marked (optional);
- a cause given to a "why" question: retried, then withheld (optional);
- grounding: numbers and times that no tool returned are listed under the answer.
Never returns silently, and never passes off an unqueried answer as fact.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Callable

import openai
from langgraph.errors import GraphRecursionError

from . import grounding

MAX_RETRIES = 2
MAX_STEPS = 12          # tool calls per attempt; the longest baseline answer used 12

WHY = re.compile(r"\bwhy\b|\bcause[ds]?\b|\breason\b", re.I)
# "causing" and "triggered by" were added on 2026-12-12 after a reply that said a fault was
# "causing the system to enter GTHSTOPPED" and was "triggered by" a child passed this check.
CAUSAL = re.compile(r"\bbecause\b|\bdue to\b|\bcaused\b|\bcausing\b|\bas a result of\b|"
                    r"\bled to\b|\btriggered by\b|\bresult(ed|ing)? in\b|\bresponsible for\b|"
                    r"\broot cause\b",
                    re.I)
# Explicit epistemic disclaimers stating that no cause is known/recorded are NOT causal claims.
CAUSAL_NEGATION = re.compile(
    r"\b(?:cannot|can't|could not|unable to|do(?:es)? not|did not|didn't|never)\s+"
    r"(?:say|tell|determine|show|record|explain|know|state|confirm)\s+"
    r"(?:what\s+)?(?:caused|the\s+root\s+cause|why)\b"
    r"|\bno\s+(?:root\s+)?cause\s+(?:is\s+)?(?:recorded|known|shown|given)\b"
    r"|\bnot\s+evidence\s+that\b",
    re.I,
)
NO_CAUSE = "The archive records what changed, not why."
OVERCLAIM = re.compile(r"archive (does not|doesn't|did not|didn't) (contain|have|hold|include|"
                       r"store)|(is|are) not (archived|stored) in|not in the archive|"
                       r"archive (has|contains) no\b|no (such |recorded )?\w+[- ]?\w* series "
                       r"(exists|in the archive)", re.I)
NOT_FOUND = ("[Note: \"not in the archive\" here only means the assistant's tools did not find "
             "it; the archive may still hold it.]")
CONTROL = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+|would you\s+)*"
    r"(?:set|start|stop|configure|unconfigure|change|switch|restart|reset|"
    r"disable|enable|clear|kill|abort|shutdown|shut\s+down|pause|resume)\b"
    r"(?!\s+(?:by\s+\w+ing|of\b|whether\b|if\b|to\s+me\b))",
    re.I,
)
CHECK_PREFIX = "[Check:"


@dataclass
class Policy:
    """What differs between the assistants."""
    source: str                                   # "IS" or "P-BEAST", for the messages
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
    checks: list[str] = field(default_factory=list)     # which checks fired, for traces
    ungrounded: list[str] = field(default_factory=list)
    zone_fixes: list[str] = field(default_factory=list)   # wrong zone labels corrected


def recursion_limit(steps: int = MAX_STEPS) -> int:
    """LangGraph counts model and tool nodes: two per tool call, plus the final reply."""
    return 2 * steps + 1


def _server_error(e: Exception) -> bool:
    """Errors 5xx of the gateway, e.g. a malformed reply of the model (HarmonyError)."""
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
    res.ungrounded, _ = bad, res.checks.append("ungrounded")
    return (f"{text}\n\n{CHECK_PREFIX} not found in the tool results, verify before use: "
            f"{', '.join(dict.fromkeys(bad))}]")


def _recorded_stop_phrases(tool_texts: list[str]) -> list[str]:
    """Extract archive-recorded StopWhileBeamInfo phrases from tool JSON so quoting them
    (e.g. 'caused by LHC') is not wrongly rejected as speculative LLM causation (ISS-012)."""
    phrases: list[str] = []
    for raw in tool_texts:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        events = data.get("events") if isinstance(data, dict) else None
        if not isinstance(events, list):
            continue
        for ev in events:
            if not isinstance(ev, dict) or ev.get("kind") != "stop_reason":
                continue
            if isinstance(ev.get("text"), str) and ev["text"]:
                phrases.append(ev["text"])
            if isinstance(ev.get("caused_by"), str) and ev["caused_by"]:
                phrases.append(f"caused by {ev['caused_by']}")
    return phrases


def _has_speculative_cause(text: str, tool_texts: list[str]) -> bool:
    """True if `text` asserts a causal explanation not grounded in a recorded stop_reason."""
    cleaned = text
    for phrase in _recorded_stop_phrases(tool_texts):
        cleaned = re.sub(re.escape(phrase), " ", cleaned, flags=re.I)
    cleaned = CAUSAL_NEGATION.sub(" ", cleaned)
    return bool(CAUSAL.search(cleaned))


def _retry_messages(msgs, note: str) -> list:
    """Drop the rejected final turn and any trailing ToolMessages so a user retry prompt
    never directly follows a ToolMessage (invalid under strict OpenAI/LiteLLM templates)."""
    trimmed = list(msgs[:-1])
    while trimmed and getattr(trimmed[-1], "type", None) == "tool":
        trimmed.pop()
    return trimmed + [{"role": "user", "content": note}]


async def run(agent, question: str, policy: Policy,
              history: list[dict] | None = None) -> Result:
    res = Result("")
    if CONTROL.search(question):
        res.checks.append("control")
        res.text = policy.control_reply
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
            messages = [{"role": "user", "content": f"(System note: your previous reply could "
                         f"not be read. Call one tool at a time with valid JSON arguments. "
                         f"Question: {question})"}]
            continue
        msgs = out["messages"]
        last = msgs[-1]
        bad = getattr(last, "invalid_tool_calls", None) or []
        used = any(getattr(m, "type", None) == "tool" for m in msgs)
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
                res.text = prefix + _ground(content, question, msgs, policy, res)
                return res
            t_texts = _tool_texts(msgs)
            if not _has_speculative_cause(content, t_texts):
                has_recorded = bool(_recorded_stop_phrases(t_texts))
                cause_prefix = "" if has_recorded else f"{NO_CAUSE}\n\n"
                res.text = prefix + cause_prefix + _ground(content, question, msgs, policy, res)
                return res
            res.checks.append("cause")
            problem = "the reply named a cause, but the archive records none"
            last_kind = "causal"
            messages = _retry_messages(
                msgs,
                f"(System note: {problem}. List only what changed and when. Do not use because, "
                f"due to, caused, causing, triggered by, resulted in, root cause or reason unless "
                f"quoting a recorded stop_reason from the tool. Original question: {question})")
            continue
        if content and not bad:
            last_unverified, problem = content, "answered without calling any tool"
            last_kind = "unverified"
            res.checks.append("no_tool")
            if policy.no_data_ok(question, content):
                res.text = content
                return res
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
