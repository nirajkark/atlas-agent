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
                    r"\bled to\b|\btriggered by\b|\bresult(ed|ing)? in\b|\bresponsible for\b",
                    re.I)
NO_CAUSE = "The archive records what changed, not why."
OVERCLAIM = re.compile(r"archive (does not|doesn't|did not|didn't) (contain|have|hold|include|"
                       r"store)|(is|are) not (archived|stored) in|not in the archive|"
                       r"archive (has|contains) no\b|no (such |recorded )?\w+[- ]?\w* series "
                       r"(exists|in the archive)", re.I)
NOT_FOUND = ("[Note: \"not in the archive\" here only means the assistant's tools did not find "
             "it; the archive may still hold it.]")
CONTROL = re.compile(r"^\s*(please\s+|can you\s+|could you\s+)*"
                     r"(set|start|stop|configure|change|switch|restart|reset)\b", re.I)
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


async def run(agent, question: str, policy: Policy) -> Result:
    res = Result("")
    messages = [{"role": "user", "content": question}]
    problem, unverified, causal, overclaim = "empty reply", None, False, None
    for _ in range(1 + policy.max_retries):
        try:
            out = await agent.ainvoke({"messages": messages})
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
            if policy.overclaim and OVERCLAIM.search(content) and not overclaim:
                overclaim = content
                res.checks.append("overclaim")
                messages = msgs[:-1] + [{"role": "user", "content":
                    f"(System note: {policy.overclaim_hint} Original question: {question})"}]
                continue
            if policy.overclaim and OVERCLAIM.search(content):
                res.text = f"{NOT_FOUND}\n\n{_ground(content, question, msgs, policy, res)}"
                return res
            if not policy.why or not WHY.search(question):
                res.text = _ground(content, question, msgs, policy, res)
                return res
            if not CAUSAL.search(content):
                res.text = f"{NO_CAUSE}\n\n{_ground(content, question, msgs, policy, res)}"
                return res
            res.checks.append("cause")
            problem = "the reply named a cause, but the archive records none"
            messages = msgs[:-1] + [{"role": "user", "content":
                f"(System note: {problem}. List only what changed and when. Do not use because, "
                f"due to, caused, causing, triggered by, resulted in or reason. Original question: {question})"}]
            causal = True
            continue
        if content and not bad:
            unverified, problem = content, "answered without calling any tool"
            res.checks.append("no_tool")
            if CONTROL.search(question):
                res.text = policy.control_reply
                return res
            if policy.no_data_ok(question, content):
                res.text = content
                return res
            hint = policy.no_tool_hint
        else:
            problem = (f"malformed tool call {bad[0].get('name')!r} with args "
                       f"{bad[0].get('args')!r}" if bad else "empty reply")
            res.checks.append("malformed" if bad else "empty")
            hint = policy.malformed_hint
        messages = msgs[:-1] + [{"role": "user", "content":
            f"(System note: {problem}. {hint} Original question: {question})"}]
    if causal:
        res.text = f"{NO_CAUSE} (The model kept naming a cause, so its reply is not shown.)"
    elif unverified:
        res.text = f"[Unverified: no {policy.source} data was queried]\n{unverified}"
    else:
        res.text = (f"[No answer: the model failed {1 + policy.max_retries} times ({problem}). "
                    "Please retry.]")
    return res
