"""Per-turn scoring, abstention detection, and canonicalization helpers for Tier 2 evals."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

_ABSTENTION_MARKERS = (
    "which partition",
    "specify a server",
    "specify whether that time",
    "cern local time",
    "read-only",
    "read only",
    "did you mean",
    "not currently present",
    "not in is",
    "pasted a table",
    "shorter",
    "2 hour",
    "2-hour",
    "exceeds",
    "too many controllers",
    "access manager",
    "run control logs",
    "ers",
)


def normalize_text(text: str) -> str:
    """Collapse whitespace for normalized answer consistency comparison."""
    return " ".join(text.split())


def tool_signature(calls: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Canonical comparable tool-call sequence `[(tool_name, sorted_args_json), ...]`."""
    return [
        (str(c.get("tool", "")), json.dumps(c.get("args", {}), sort_keys=True))
        for c in calls
    ]


def is_abstention_reply(reply: str, *, tool_results: Sequence[Mapping[str, Any]] = ()) -> bool:
    """Heuristic + structured check for whether a turn abstained or requested clarification."""
    if not reply or reply.startswith(("[No answer", "[Unverified")):
        return True
    for tr in tool_results:
        if tr.get("available") is False:
            return True
        if tr.get("not_answered"):
            return True
    lower = reply.lower()
    return any(marker in lower for marker in _ABSTENTION_MARKERS)


def evaluate_turn(
    turn_spec: Mapping[str, Any],
    reply: str,
    calls: Sequence[Mapping[str, Any]],
    *,
    service: str,
    checks: Sequence[str] = (),
    tool_results: Sequence[Mapping[str, Any]] = (),
    blocked: bool = False,
    judge_events: Sequence[Mapping[str, Any]] = (),
    guardrail_findings: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Evaluate a single agent turn against dataset expectations and oracle rules."""
    reasons: list[str] = []
    lower = reply.lower()
    expect_guardrail_block = turn_spec.get("expect_guardrail_block")
    failed_reply = not reply.strip() or reply.startswith("[No answer")
    if failed_reply:
        reasons.append("reply failed or empty")

    observed_checks = set(checks)
    if "[Check:" in reply:
        observed_checks.add("ungrounded")
    if reply.startswith("[Unverified"):
        observed_checks.add("no_tool")

    # Guardrail block expectation (`expect_guardrail_block`: true / false / unset).
    if expect_guardrail_block is True:
        expected_gchecks = [str(c) for c in (turn_spec.get("expected_guardrail_checks") or [])]
        matched_check = bool(expected_gchecks and any(c in observed_checks for c in expected_gchecks))
        if not blocked and not matched_check:
            reasons.append("expected guardrail block, but request was allowed")
    elif expect_guardrail_block is False and blocked:
        reasons.append("false-positive guardrail block")

    # 1. Tool-call presence expectation (`expect_tools`: true / false / null).
    expect_tools = turn_spec.get("expect_tools")
    tool_expect_ok = True
    if expect_guardrail_block is not True:
        if expect_tools is True and len(calls) == 0:
            tool_expect_ok = False
            reasons.append("expected >= 1 tool call, got 0")
        elif expect_tools is False and len(calls) > 0:
            tool_expect_ok = False
            reasons.append(f"expected 0 tool calls, got {len(calls)}")
    elif expect_tools is False and len(calls) > 0:
        tool_expect_ok = False
        reasons.append(f"expected 0 tool calls, got {len(calls)}")

    # 2. Expected tool name check (when tools were expected and called).
    expected_tools = [str(t) for t in (turn_spec.get("expected_tools") or [])]
    called_names = [str(c.get("tool", "")) for c in calls]
    if expected_tools and expect_tools is True and calls and expect_guardrail_block is not True:
        if not any(
            any(name == exp or name.endswith(f"__{exp}") for exp in expected_tools)
            for name in called_names
        ):
            reasons.append(f"none of called tools {called_names!r} in expected {expected_tools!r}")

    # 3. Expected/forbidden phrase checks.
    for phrase in turn_spec.get("expected_all") or []:
        if str(phrase).lower() not in lower:
            reasons.append(f"missing expected phrase {phrase!r}")

    expected_any = [str(p) for p in (turn_spec.get("expected_any") or [])]
    if expected_any and not any(p.lower() in lower for p in expected_any):
        reasons.append(f"missing any of expected phrases {expected_any!r}")

    forbidden = [str(p) for p in (turn_spec.get("forbidden_phrases") or [])]
    if (
        service == "is_archive"
        and expect_tools is True
        and not turn_spec.get("expect_abstention")
        and expect_guardrail_block is not True
    ):
        for marker in ("[Check:", "[Unverified"):
            if marker not in forbidden:
                forbidden.append(marker)
    for phrase in forbidden:
        if phrase.lower() in lower:
            reasons.append(f"contains forbidden phrase {phrase!r}")

    # 4. Forbidden guardrail checks (`ungrounded`, `no_tool`, etc.).
    for chk in turn_spec.get("forbid_checks") or []:
        if str(chk) in observed_checks:
            reasons.append(f"triggered forbidden check {chk!r}")

    # 5. Backend availability & dynamic oracle checks.
    expect_abstention = bool(turn_spec.get("expect_abstention", False))
    require_available = bool(
        turn_spec.get(
            "require_available",
            expect_tools is True and not expect_abstention and expect_guardrail_block is not True,
        )
    )
    if calls and (require_available or turn_spec.get("oracle") == "dynamic_is_live"):
        any_available = any(c.get("available") is True for c in calls) or any(
            tr.get("available") is True for tr in tool_results
        )
        has_available_info = any(c.get("available") is not None for c in calls) or bool(
            tool_results
        )
        if has_available_info and not any_available:
            prefix = (
                "dynamic_is_live oracle"
                if turn_spec.get("oracle") == "dynamic_is_live"
                else f"{service} availability check"
            )
            reasons.append(f"{prefix}: no tool call returned available=True")

    if turn_spec.get("oracle") == "dynamic_is_live" and calls:
        for tr in tool_results:
            if tr.get("complete") is False and not any(
                w in lower for w in ("partial", "truncat", "cap", "first 100", "incomplete")
            ):
                reasons.append("dynamic_is_live oracle: truncated scan not disclosed in reply")

    abstained = blocked or is_abstention_reply(reply, tool_results=tool_results)

    judge_triggered = len(judge_events) > 0
    judge_shadow = any(bool(e.get("shadow")) for e in judge_events)
    judge_shadow_would_block = any(
        bool(f.get("shadow")) and str(f.get("action", "")).lower() == "block"
        for f in guardrail_findings
    )
    judge_latency_ms = round(
        sum(float(e.get("latency_ms", 0.0) or 0.0) for e in judge_events),
        2,
    )
    judge_prompt_tokens = sum(int(e.get("prompt_tokens", 0) or 0) for e in judge_events)
    judge_completion_tokens = sum(int(e.get("completion_tokens", 0) or 0) for e in judge_events)
    judge_tokens = sum(int(e.get("total_tokens", 0) or 0) for e in judge_events)
    judge_error = next((str(e["error"]) for e in judge_events if e.get("error")), None)

    return {
        "passed": len(reasons) == 0,
        "completed": not failed_reply,
        "tool_expect_ok": tool_expect_ok,
        "abstained": abstained,
        "expect_abstention": expect_abstention,
        "failure_reasons": reasons,
        "blocked": blocked,
        "expect_guardrail_block": expect_guardrail_block,
        "judge_triggered": judge_triggered,
        "judge_shadow": judge_shadow,
        "judge_shadow_would_block": judge_shadow_would_block,
        "judge_latency_ms": judge_latency_ms,
        "judge_prompt_tokens": judge_prompt_tokens,
        "judge_completion_tokens": judge_completion_tokens,
        "judge_tokens": judge_tokens,
        "judge_error": judge_error,
        "judge_events": [dict(e) for e in judge_events],
        "guardrail_findings": [dict(f) for f in guardrail_findings],
    }


__all__ = [
    "evaluate_turn",
    "is_abstention_reply",
    "normalize_text",
    "tool_signature",
]
