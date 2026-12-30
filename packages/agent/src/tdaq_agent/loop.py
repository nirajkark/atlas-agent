"""Shared answer loop and LLM instrumentation for TDAQ agents.

Coordinates the four-stage `GuardrailPipeline` (`PRE_INPUT`, `PRE_TOOL` / `POST_TOOL` via
`bridge`, and deterministic `POST_OUTPUT`) with retries, freshness checks, Typed Grounding v2,
Gate 4E history retention, and backward-compatible `Policy` support.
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

from tdaq_agent.bridge import bind_turn_evidence, reset_turn_evidence
from tdaq_agent.events import (
    ConsoleEventSink,
    EventSink,
    GuardrailJudgeEvent,
    GuardrailTriggeredEvent,
    LlmRequestEvent,
    TurnCompletedEvent,
    TurnEvent,
)
from tdaq_contracts import describe
from tdaq_guardrails import freshness, input_gates
from tdaq_guardrails.pipeline import GuardrailPipeline, should_retain_in_history
from tdaq_guardrails.policy import GroundingSpec, GuardrailConfig, PolicySpec, TemporalPolicy
from tdaq_guardrails.tool_boundary import unwrap_tool_output
from tdaq_guardrails.types import (
    FailureClass,
    GuardrailAction,
    GuardrailFinding,
    GuardrailMode,
    GuardrailStage,
    JudgeTelemetry,
    TurnEvidence,
)

MAX_RETRIES = 2
MAX_STEPS = 12
CHECK_PREFIX = "[Check:"


def should_save_to_history(reply: str | Result, *, blocked: bool = False) -> bool:
    """Gate 4E: True when an assistant reply is safe to store in conversation history."""
    if isinstance(reply, Result):
        return should_retain_in_history(reply.text, blocked=blocked or reply.blocked)
    return should_retain_in_history(reply, blocked=blocked)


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
    """Service-specific settings of the answer loop (backward-compatible wrapper over `PolicySpec`)."""

    source: str
    no_tool_hint: str
    malformed_hint: str = "Call the right tool with valid JSON arguments, then answer."
    grounding: str = "mark"  # "off" or "mark"
    max_retries: int = MAX_RETRIES
    pre_check: Callable[[str, Sequence[dict]], tuple[str, str] | None] | None = None
    ground_with_prior: bool = False
    spec: PolicySpec | None = None

    @classmethod
    def from_spec(cls, spec: PolicySpec, *, grounding: str | None = None) -> Policy:
        """Construct a backward-compatible `Policy` backed by a declarative `PolicySpec`."""
        eff_grounding = (
            grounding if grounding is not None else ("mark" if spec.grounding.enabled else "off")
        )
        eff_enabled = eff_grounding != "off"
        effective_spec = (
            spec
            if spec.grounding.enabled == eff_enabled
            else spec.model_copy(
                update={"grounding": spec.grounding.model_copy(update={"enabled": eff_enabled})}
            )
        )
        return cls(
            source=spec.source_name,
            no_tool_hint=spec.no_tool_hint,
            malformed_hint=spec.malformed_hint,
            grounding=eff_grounding,
            max_retries=spec.max_retries,
            pre_check=(
                input_gates.missing_timezone_gate
                if spec.temporal.require_explicit_timezone
                else None
            ),
            ground_with_prior=spec.temporal.allow_prior_turn_grounding,
            spec=effective_spec,
        )

    def to_spec(self) -> PolicySpec:
        """Return the underlying `PolicySpec`, synthesizing one from legacy fields if absent."""
        eff_enabled = self.grounding != "off"
        if self.spec is not None:
            return self.spec.model_copy(
                update={
                    "max_retries": self.max_retries,
                    "no_tool_hint": self.no_tool_hint,
                    "malformed_hint": self.malformed_hint,
                    "grounding": self.spec.grounding.model_copy(update={"enabled": eff_enabled}),
                    "temporal": self.spec.temporal.model_copy(
                        update={"allow_prior_turn_grounding": self.ground_with_prior}
                    ),
                }
            )
        service_id = self.source.strip().lower().replace(" ", "_").replace("-", "_") or "tdaq"
        return PolicySpec(
            service_id=service_id,
            source_name=self.source,
            scope_description=f"ATLAS TDAQ {self.source} telemetry",
            no_tool_hint=self.no_tool_hint,
            malformed_hint=self.malformed_hint,
            max_retries=self.max_retries,
            temporal=TemporalPolicy(
                require_explicit_timezone=(self.pre_check is input_gates.missing_timezone_gate),
                allow_prior_turn_grounding=self.ground_with_prior,
            ),
            grounding=GroundingSpec(enabled=eff_enabled),
        )


@dataclass
class Result:
    """Structured outcome of a single agent turn."""

    text: str
    checks: list[str] = field(default_factory=list)
    ungrounded: list[str] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    blocked: bool = False
    findings: list[GuardrailFinding] = field(default_factory=list)
    judge_telemetry: list[JudgeTelemetry] = field(default_factory=list)


def recursion_limit(steps: int = MAX_STEPS) -> int:
    """LangGraph counts model and tool nodes: two per tool call, plus the final reply."""
    return 2 * steps + 1


def _server_error(e: Exception) -> bool:
    return isinstance(e, openai.InternalServerError) or isinstance(
        e.__cause__, openai.InternalServerError
    )


def _tool_texts(messages) -> list[str]:
    return [
        unwrap_tool_output(str(m.content))
        for m in messages
        if getattr(m, "type", None) == "tool"
    ]


def _parse_tool_dicts(texts: Sequence[str]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for raw in texts:
        unwrapped = unwrap_tool_output(raw)
        try:
            obj = json.loads(unwrapped)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict):
            parsed.append(obj)
    return parsed


def _normalize_check_name(check: str) -> str:
    if check == "pasted_table":
        return "table_paste"
    if check == "typed_grounding_v2":
        return "ungrounded"
    return check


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
    guardrails: GuardrailPipeline | None = None,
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

    if guardrails is not None:
        pipeline = guardrails
        policy_spec = guardrails.policy
    else:
        policy_spec = policy.to_spec()
        pipeline = GuardrailPipeline(
            policy_spec,
            GuardrailConfig(mode=GuardrailMode.DETERMINISTIC),
        )

    res = Result("")
    prior = list(history or [])
    evidence = TurnEvidence(question=question)
    token = bind_turn_evidence(evidence)

    try:
        # Stage 1: PRE_INPUT (Tier 0 bounds/Unicode -> Tier 1 gates/risk -> optional Tier 2 judge)
        in_verdict = await pipeline.check_input(question, prior, evidence=evidence)
        if in_verdict.telemetry is not None:
            tel = in_verdict.telemetry
            res.judge_telemetry.append(tel)
            _emit(
                GuardrailJudgeEvent(
                    stage=tel.stage.value,
                    model=tel.model,
                    dimensions=tel.dimensions,
                    latency_ms=tel.latency_ms,
                    prompt_tokens=tel.prompt_tokens,
                    completion_tokens=tel.completion_tokens,
                    total_tokens=tel.total_tokens,
                    structured_mode=tel.structured_mode,
                    action=in_verdict.action.value,
                    shadow=tel.shadow,
                    error=tel.error,
                )
            )

        for finding in in_verdict.findings:
            res.findings.append(finding)
            norm_check = _normalize_check_name(finding.check)
            if not finding.shadow:
                res.checks.append(norm_check)
            detail_text = (
                in_verdict.reply_override
                if in_verdict.action == GuardrailAction.CLARIFY and in_verdict.reply_override
                else finding.detail
            )
            _emit(
                GuardrailTriggeredEvent(
                    check=norm_check,
                    detail=detail_text,
                    stage=finding.stage.value,
                    tier=finding.tier,
                    failure_class=finding.failure_class.value,
                    action=finding.action.value,
                    shadow=finding.shadow,
                )
            )

        if in_verdict.action in (GuardrailAction.CLARIFY, GuardrailAction.BLOCK):
            res.text = in_verdict.reply_override or ""
            res.blocked = in_verdict.action == GuardrailAction.BLOCK
            return _finish(res)

        cleaned_question = (
            in_verdict.cleaned_text if in_verdict.cleaned_text is not None else question
        )

        # Preserve custom legacy `policy.pre_check` callbacks when not already handled by PolicySpec.
        timezone_already_checked = (
            pipeline.config.mode != GuardrailMode.OFF
            and policy_spec.temporal.require_explicit_timezone
            and policy.pre_check is input_gates.missing_timezone_gate
        )
        if policy.spec is None and policy.pre_check is not None and not timezone_already_checked:
            hit = policy.pre_check(cleaned_question, prior)
            if hit is not None:
                check_name, reply_text = hit
                res.checks.append(check_name)
                res.text = reply_text
                _emit(
                    GuardrailTriggeredEvent(
                        check=check_name,
                        detail=reply_text,
                        stage=GuardrailStage.PRE_INPUT.value,
                        tier=1,
                        failure_class=FailureClass.INPUT_CLARITY.value,
                        action=GuardrailAction.CLARIFY.value,
                    )
                )
                return _finish(res)

        messages: list[Any] = [*prior, {"role": "user", "content": cleaned_question}]
        problem = "empty reply"
        last_kind = "failed"  # "failed" | "unverified"
        last_unverified = ""
        effective_prior = (
            prior_tool_results if policy_spec.temporal.allow_prior_turn_grounding else None
        )

        for _ in range(1 + policy.max_retries):
            try:
                out = await agent.ainvoke({"messages": messages})
            except openai.APITimeoutError:
                res.checks.append("timeout")
                res.text = (
                    "[No answer: the LLM gateway timed out; "
                    "please retry or ask a narrower question.]"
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
                            f"Question: {cleaned_question})"
                        ),
                    },
                ]
                continue

            msgs = out["messages"]
            last = msgs[-1]
            bad = getattr(last, "invalid_tool_calls", None) or []
            turn_msgs = msgs[len(prior) :]
            turn_tool_texts = _tool_texts(turn_msgs)
            used = bool(turn_tool_texts)
            content = last.content if isinstance(last.content, str) else str(last.content or "")
            content = freshness.strip_live_snapshot(content)

            if content and not bad:
                # If tools ran without going through `bridge.mcp_tools` (e.g. scripted unit tests),
                # populate `evidence` from the LangGraph ToolMessages so Stage 4 sees them.
                if turn_tool_texts and not evidence.raw_tool_results:
                    for raw_t in turn_tool_texts:
                        pipeline.check_tool_result("tool", {}, raw_t, evidence)

                # Stage 4: POST_OUTPUT (strictly Tier 0/1 deterministic — 0 judge calls)
                out_verdict = pipeline.check_output(
                    cleaned_question,
                    content,
                    evidence,
                    used_tools=used,
                    prior_tool_results=effective_prior,
                )
                res.findings.extend(out_verdict.findings)

                if out_verdict.action == GuardrailAction.BLOCK:
                    for finding in out_verdict.findings:
                        res.checks.append(finding.check)
                        _emit(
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
                    res.blocked = True
                    res.text = out_verdict.reply_override or "[Blocked by guardrail]"
                    return _finish(res)

                if out_verdict.action == GuardrailAction.RETRY:
                    last_unverified = content
                    problem = "stated telemetry without calling any tool"
                    last_kind = "unverified"
                    res.checks.append("no_tool")
                    _emit(
                        GuardrailTriggeredEvent(
                            check="no_tool",
                            detail=problem,
                            stage=GuardrailStage.POST_OUTPUT.value,
                            tier=1,
                            failure_class=FailureClass.UNBACKED_CLAIM.value,
                            action=GuardrailAction.RETRY.value,
                        )
                    )
                    hint = out_verdict.retry_hint or policy.no_tool_hint
                elif out_verdict.action == GuardrailAction.ANNOTATE:
                    if used:
                        res.tool_results = _parse_tool_dicts(turn_tool_texts)
                    ann_lines: list[str] = []
                    for finding in out_verdict.findings:
                        norm_check = _normalize_check_name(finding.check)
                        res.checks.append(norm_check)
                        _emit(
                            GuardrailTriggeredEvent(
                                check=norm_check,
                                detail=finding.detail,
                                stage=finding.stage.value,
                                tier=finding.tier,
                                failure_class=finding.failure_class.value,
                                action=finding.action.value,
                                shadow=finding.shadow,
                            )
                        )
                        if finding.check == "typed_grounding_v2":
                            res.ungrounded = [
                                item.strip()
                                for item in finding.detail.split(", ")
                                if item.strip()
                            ]
                            ann_lines.append(
                                f"{CHECK_PREFIX} not found in the tool results, "
                                f"verify before use: {finding.detail}]"
                            )
                        else:
                            ann_lines.append(finding.detail)
                    if not ann_lines and out_verdict.annotation:
                        ann_lines.append(out_verdict.annotation)
                    res.text = f"{content}\n\n" + "\n".join(ann_lines)
                    return _finish(res)
                else:
                    if used:
                        res.tool_results = _parse_tool_dicts(turn_tool_texts)
                    res.text = (
                        out_verdict.cleaned_text
                        if out_verdict.cleaned_text is not None
                        else content
                    )
                    return _finish(res)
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
                f"(System note: {problem}. {hint} Original question: {cleaned_question})",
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
    finally:
        reset_turn_evidence(token)
