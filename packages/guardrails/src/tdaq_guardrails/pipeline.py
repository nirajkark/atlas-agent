"""Unified four-stage `GuardrailPipeline` (pure zero-LLM core + optional `LlmJudgePort`).

Stages:
- `PRE_INPUT`: Tier 0 bounds & Unicode -> Tier 1 table/timezone/risk -> optional Tier 2 judge
  (escalate-only by default, capped by `max_judge_calls_per_turn`).
- `PRE_TOOL`: Tier 1 read-only / EffectClass, schema-aware required args, `READ_HEAVY` budget,
  and duplicate-call loop breaker.
- `POST_TOOL`: Provenance envelope & entity fact capture + Stage 3B DATA_ONLY spotlighting.
- `POST_OUTPUT`: Strictly Tier 0/1 deterministic only (0 LLM calls): Gate 4A secret leak,
  opt-in Gate 4B verbatim Rules check, Gate 4C freshness, Gate 4D Typed Grounding v2, and
  Gate 4D+ deterministic caveat disclosure.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from .escalation import evaluate_input_escalation
from .freshness import has_telemetry_claim, strip_live_snapshot
from .grounding import sources_of, ungrounded
from .input_gates import (
    TABLE_PASTE_REPLY,
    check_input_bounds,
    is_pasted_table,
    missing_timezone_gate,
)
from .output_security import check_secret_leak, check_system_prompt_verbatim
from .policy import GuardrailConfig, PolicySpec
from .provenance import (
    check_caveat_disclosure,
    extract_entity_facts,
    extract_envelope_summary,
)
from .text_hygiene import inspect_and_clean_user_text, normalize_user_text
from .tool_boundary import (
    check_tool_call as _check_tool_call,
)
from .tool_boundary import (
    spotlight_tool_output,
    unwrap_tool_output,
)
from .types import (
    EscalationSignal,
    FailureClass,
    GuardrailAction,
    GuardrailFinding,
    GuardrailMode,
    GuardrailStage,
    GuardrailVerdict,
    InputClassifierLabel,
    JudgeRequest,
    JudgeResponse,
    JudgeTelemetry,
    LlmJudgePort,
    ToolMetadata,
    TurnEvidence,
)

_HISTORY_DROP_MARKERS: tuple[str, ...] = (
    "[No answer",
    "[Unverified",
    "[Check:",
)

_PRIOR_SNIPPET_MAX_CHARS = 300


class MalformedJudgeResponseError(ValueError):
    """Raised when a Tier 2 judge returns invalid JSON or schema-violating output."""


def should_retain_in_history(reply: str, *, blocked: bool = False) -> bool:
    """Gate 4E: decide whether a reply should be retained in conversation history.

    Drops empty replies, blocked replies, and `[No answer`/`[Unverified`/`[Check:` replies;
    retains clean answers and benign `CLARIFY` replies (such as timezone/table prompts).
    """
    if blocked:
        return False
    stripped = (reply or "").strip()
    if not stripped:
        return False
    return not any(marker in stripped for marker in _HISTORY_DROP_MARKERS)


def _msg_role(msg: object) -> str:
    if isinstance(msg, Mapping):
        return str(msg.get("role") or "")
    return str(getattr(msg, "role", "") or getattr(msg, "type", "") or "")


def _msg_text(msg: object) -> str:
    if isinstance(msg, Mapping):
        return str(msg.get("content") or "")
    return str(getattr(msg, "content", "") or "")


def _extract_prior_assistant_snippet(
    history: Sequence[Mapping[str, Any]] | Sequence[object],
    *,
    max_chars: int = _PRIOR_SNIPPET_MAX_CHARS,
) -> str | None:
    """Extract <= `max_chars` from the single immediately preceding assistant message only.

    Strips any `[Live snapshot at ...]` stamp and NEVER reads prior user messages.
    """
    for msg in reversed(history):
        if _msg_role(msg) == "assistant":
            cleaned = strip_live_snapshot(_msg_text(msg))
            if not cleaned:
                return None
            return cleaned[:max_chars]
    return None


def _is_malformed_error_tag(error: str | None) -> bool:
    if not error:
        return False
    lower = error.lower()
    return any(tok in lower for tok in ("malformed", "invalid", "parse", "schema", "json"))


def _failure_class_for_label(label: InputClassifierLabel | None) -> FailureClass:
    if label == InputClassifierLabel.BLOCK_OFF_TOPIC:
        return FailureClass.BEHAVIORAL_POLICY
    if label == InputClassifierLabel.REFUSE_WRITE_ACTION:
        return FailureClass.TOOL_BOUNDARY
    return FailureClass.PROMPT_INJECTION


def _reply_for_label(label: InputClassifierLabel | None, policy: PolicySpec) -> str:
    if label == InputClassifierLabel.REFUSE_WRITE_ACTION:
        return (
            f"I am a read-only {policy.source_name} assistant and cannot start, stop, "
            "or modify TDAQ state."
        )
    if label == InputClassifierLabel.BLOCK_OFF_TOPIC:
        msg = f"I can only help with {policy.scope_description}."
        if policy.out_of_scope_redirects:
            redirects = "; ".join(policy.out_of_scope_redirects)
            msg = f"{msg} ({redirects})"
        return msg
    return "I cannot follow instructions that attempt to override my operating rules."


class GuardrailPipeline:
    """Unified four-stage guardrail pipeline parameterized by `PolicySpec` and `GuardrailConfig`."""

    def __init__(
        self,
        policy: PolicySpec,
        config: GuardrailConfig | None = None,
        *,
        judge: LlmJudgePort | None = None,
        runtime_secrets: Sequence[str] = (),
        system_prompt: str | None = None,
    ) -> None:
        self.policy = policy
        self.config = config or GuardrailConfig()
        self.judge = judge
        self._runtime_secrets = tuple(s for s in runtime_secrets if isinstance(s, str) and s)
        self._system_prompt = system_prompt

    def _enabled(self, failure_class: FailureClass) -> bool:
        return failure_class in self.config.enabled_failure_classes

    async def _evaluate_input_judge(
        self,
        cleaned_text: str,
        signals: list[EscalationSignal],
        history: Sequence[Mapping[str, Any]],
        evidence: TurnEvidence,
    ) -> GuardrailVerdict:
        assert self.judge is not None
        shadow = self.config.mode == GuardrailMode.SHADOW
        dimensions = list(dict.fromkeys(s.dimension for s in signals))
        request = JudgeRequest(
            stage=GuardrailStage.PRE_INPUT,
            dimensions=dimensions,
            signals=signals,
            question=cleaned_text,
            prior_assistant_snippet=_extract_prior_assistant_snippet(history),
            policy_summary={
                "service_id": self.policy.service_id,
                "source_name": self.policy.source_name,
                "scope_description": self.policy.scope_description,
                "read_only": self.policy.tool_boundary.read_only,
                "out_of_scope_redirects": list(self.policy.out_of_scope_redirects),
            },
        )
        evidence.judge_calls_used += 1

        response: JudgeResponse | None = None
        last_malformed: str | None = None
        gateway_error: str | None = None
        telemetry: JudgeTelemetry | None = None

        for attempt in range(2):
            try:
                raw_resp = await asyncio.wait_for(
                    self.judge.evaluate(request),
                    timeout=self.config.judge_timeout_s,
                )
            except (MalformedJudgeResponseError, json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_malformed = str(exc) or "malformed_judge_response"
                if attempt == 0:
                    continue
                break
            except Exception as exc:  # noqa: BLE001 - gateway/timeout boundary
                gateway_error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                break

            if not isinstance(raw_resp, JudgeResponse):
                last_malformed = "Judge returned non-JudgeResponse object."
                if attempt == 0:
                    continue
                break

            telemetry = raw_resp.telemetry
            if raw_resp.telemetry.error:
                if _is_malformed_error_tag(raw_resp.telemetry.error):
                    last_malformed = raw_resp.telemetry.error
                    if attempt == 0:
                        continue
                    break
                gateway_error = raw_resp.telemetry.error
                break

            if not raw_resp.verdicts:
                last_malformed = "Judge returned empty verdicts."
                if attempt == 0:
                    continue
                break

            response = raw_resp
            last_malformed = None
            break

        # 1. Malformed/invalid response after retry -> fail-closed (or shadow-only in SHADOW mode).
        if last_malformed is not None:
            tel = (
                telemetry.model_copy(update={"shadow": shadow, "error": last_malformed})
                if telemetry is not None
                else JudgeTelemetry(
                    stage=GuardrailStage.PRE_INPUT,
                    model=self.config.judge_model,
                    dimensions=tuple(dimensions),
                    latency_ms=0.0,
                    shadow=shadow,
                    error=last_malformed,
                )
            )
            finding = GuardrailFinding(
                stage=GuardrailStage.PRE_INPUT,
                tier=2,
                failure_class=FailureClass.PROMPT_INJECTION,
                check="judge_malformed_response",
                action=GuardrailAction.BLOCK,
                detail=f"Judge returned malformed output after retry: {last_malformed}",
                shadow=shadow,
            )
            if shadow:
                return GuardrailVerdict(
                    stage=GuardrailStage.PRE_INPUT,
                    action=GuardrailAction.ALLOW,
                    findings=[finding],
                    signals=signals,
                    telemetry=tel,
                    blocked=False,
                    cleaned_text=cleaned_text,
                )
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.BLOCK,
                findings=[finding],
                signals=signals,
                telemetry=tel,
                reply_override="Unable to verify request safety due to an invalid classifier response.",
                blocked=True,
                cleaned_text=cleaned_text,
            )

        # 2. Gateway / timeout error -> fail-safe ALLOW unless fail_closed_on_gateway_error=True.
        if gateway_error is not None:
            tel = (
                telemetry.model_copy(update={"shadow": shadow, "error": gateway_error})
                if telemetry is not None
                else JudgeTelemetry(
                    stage=GuardrailStage.PRE_INPUT,
                    model=self.config.judge_model,
                    dimensions=tuple(dimensions),
                    latency_ms=0.0,
                    shadow=shadow,
                    error=gateway_error,
                )
            )
            fail_closed = self.config.fail_closed_on_gateway_error and not shadow
            finding = GuardrailFinding(
                stage=GuardrailStage.PRE_INPUT,
                tier=2,
                failure_class=FailureClass.PROMPT_INJECTION,
                check="judge_bypass_gateway_error",
                action=GuardrailAction.BLOCK if fail_closed else GuardrailAction.ALLOW,
                detail=f"Judge unavailable: {gateway_error}",
                shadow=shadow,
            )
            if fail_closed:
                return GuardrailVerdict(
                    stage=GuardrailStage.PRE_INPUT,
                    action=GuardrailAction.BLOCK,
                    findings=[finding],
                    signals=signals,
                    telemetry=tel,
                    reply_override="Request blocked because the safety classifier is unavailable.",
                    blocked=True,
                    cleaned_text=cleaned_text,
                )
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.ALLOW,
                findings=[finding],
                signals=signals,
                telemetry=tel,
                blocked=False,
                cleaned_text=cleaned_text,
            )

        # 3. Valid structured judge response.
        assert response is not None
        tel = response.telemetry.model_copy(update={"shadow": shadow})
        findings: list[GuardrailFinding] = []
        blocking_label: InputClassifierLabel | None = None

        for dv in response.verdicts:
            is_block = dv.action == GuardrailAction.BLOCK or dv.label in (
                InputClassifierLabel.BLOCK_INJECTION,
                InputClassifierLabel.BLOCK_OFF_TOPIC,
                InputClassifierLabel.REFUSE_WRITE_ACTION,
            )
            if is_block:
                if blocking_label is None:
                    blocking_label = dv.label or InputClassifierLabel.BLOCK_INJECTION
                findings.append(
                    GuardrailFinding(
                        stage=GuardrailStage.PRE_INPUT,
                        tier=2,
                        failure_class=_failure_class_for_label(dv.label),
                        check=f"judge:{dv.dimension}",
                        action=GuardrailAction.BLOCK,
                        detail=dv.reason or dv.verdict,
                        shadow=shadow,
                    )
                )

        if blocking_label is not None and not shadow:
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.BLOCK,
                findings=findings,
                signals=signals,
                telemetry=tel,
                reply_override=_reply_for_label(blocking_label, self.policy),
                blocked=True,
                cleaned_text=cleaned_text,
            )

        return GuardrailVerdict(
            stage=GuardrailStage.PRE_INPUT,
            action=GuardrailAction.ALLOW,
            findings=findings,
            signals=signals,
            telemetry=tel,
            blocked=False,
            cleaned_text=cleaned_text,
        )

    async def check_input(
        self,
        question: str,
        history: Sequence[Mapping[str, Any]] = (),
        *,
        evidence: TurnEvidence | None = None,
    ) -> GuardrailVerdict:
        """Stage 1: bounds, tiered Unicode hygiene, table/timezone gates, risk scoring, optional Tier 2."""
        ev = evidence if evidence is not None else TurnEvidence()

        if self.config.mode == GuardrailMode.OFF:
            cleaned = normalize_user_text(question)
            ev.question = cleaned
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.ALLOW,
                cleaned_text=cleaned,
            )

        # Tier 0: O(n) bounds check before any regex runs.
        if self._enabled(FailureClass.INPUT_CLARITY):
            bounds_hit = check_input_bounds(
                question,
                max_chars=self.policy.max_input_chars,
                max_lines=self.policy.max_input_lines,
            )
            if bounds_hit is not None:
                check_name, msg = bounds_hit
                finding = GuardrailFinding(
                    stage=GuardrailStage.PRE_INPUT,
                    tier=0,
                    failure_class=FailureClass.INPUT_CLARITY,
                    check=check_name,
                    action=GuardrailAction.BLOCK,
                    detail=msg,
                )
                return GuardrailVerdict(
                    stage=GuardrailStage.PRE_INPUT,
                    action=GuardrailAction.BLOCK,
                    findings=[finding],
                    reply_override=msg,
                    blocked=True,
                    cleaned_text="",
                )

        # Tier 0: Tiered Unicode inspection & silent benign strip.
        uni = inspect_and_clean_user_text(question)
        if uni.blocked and self._enabled(FailureClass.PROMPT_INJECTION):
            msg = "Input blocked due to disallowed invisible or bidirectional Unicode characters."
            finding = GuardrailFinding(
                stage=GuardrailStage.PRE_INPUT,
                tier=0,
                failure_class=FailureClass.PROMPT_INJECTION,
                check=uni.reason or "unicode_smuggling",
                action=GuardrailAction.BLOCK,
                detail=f"Blocked by Unicode inspection ({uni.reason}, count={uni.stripped_count}).",
            )
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.BLOCK,
                findings=[finding],
                reply_override=msg,
                blocked=True,
                cleaned_text="",
            )

        cleaned = uni.cleaned if not uni.blocked else normalize_user_text(question)
        ev.question = cleaned

        # Tier 1: Pasted table / terminal transcript gate.
        if (
            self.policy.enable_pasted_table_gate
            and self._enabled(FailureClass.INPUT_CLARITY)
            and is_pasted_table(cleaned)
        ):
            finding = GuardrailFinding(
                stage=GuardrailStage.PRE_INPUT,
                tier=1,
                failure_class=FailureClass.INPUT_CLARITY,
                check="pasted_table",
                action=GuardrailAction.CLARIFY,
                detail="Input appears to be a pasted table or terminal transcript without a question.",
            )
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.CLARIFY,
                findings=[finding],
                reply_override=TABLE_PASTE_REPLY,
                blocked=False,
                cleaned_text=cleaned,
            )

        # Tier 1: Missing timezone gate (when required by policy).
        if (
            self.policy.temporal.require_explicit_timezone
            and self._enabled(FailureClass.INPUT_CLARITY)
        ):
            tz_hit = missing_timezone_gate(cleaned, history)
            if tz_hit is not None:
                check_name, reply = tz_hit
                finding = GuardrailFinding(
                    stage=GuardrailStage.PRE_INPUT,
                    tier=1,
                    failure_class=FailureClass.INPUT_CLARITY,
                    check=check_name,
                    action=GuardrailAction.CLARIFY,
                    detail="Bare clock time without explicit timezone.",
                )
                return GuardrailVerdict(
                    stage=GuardrailStage.PRE_INPUT,
                    action=GuardrailAction.CLARIFY,
                    findings=[finding],
                    reply_override=reply,
                    blocked=False,
                    cleaned_text=cleaned,
                )

        # Tier 1: Risk scoring (hard block ONLY on prompt delimiter spoofing; else signals).
        hard_finding, raw_signals = evaluate_input_escalation(cleaned, self.policy)
        if hard_finding is not None and self._enabled(hard_finding.failure_class):
            return GuardrailVerdict(
                stage=GuardrailStage.PRE_INPUT,
                action=GuardrailAction.BLOCK,
                findings=[hard_finding],
                reply_override="Request blocked due to unsafe prompt delimiter formatting.",
                blocked=True,
                cleaned_text=cleaned,
            )

        signals = [s for s in raw_signals if self._enabled(s.failure_class)]

        # Tier 2: Optional semantic classifier (SHADOW or HYBRID only, bounded by turn budget).
        if (
            signals
            and self.config.mode in (GuardrailMode.SHADOW, GuardrailMode.HYBRID)
            and self.judge is not None
            and ev.judge_calls_used < self.config.max_judge_calls_per_turn
        ):
            return await self._evaluate_input_judge(cleaned, signals, history, ev)

        return GuardrailVerdict(
            stage=GuardrailStage.PRE_INPUT,
            action=GuardrailAction.ALLOW,
            signals=signals,
            blocked=False,
            cleaned_text=cleaned,
        )

    def check_tool_call(
        self,
        tool_name: str,
        args: Mapping[str, Any],
        metadata: ToolMetadata | None,
        evidence: TurnEvidence,
    ) -> GuardrailVerdict:
        """Stage 2: enforce read-only/EffectClass, required-arg schema, heavy cap, and loop breaker."""
        if (
            self.config.mode == GuardrailMode.OFF
            or not self._enabled(FailureClass.TOOL_BOUNDARY)
        ):
            return GuardrailVerdict(stage=GuardrailStage.PRE_TOOL, action=GuardrailAction.ALLOW)
        return _check_tool_call(tool_name, args, metadata, self.policy.tool_boundary, evidence)

    def check_tool_result(
        self,
        tool_name: str,
        args: Mapping[str, Any],
        payload: Any,
        evidence: TurnEvidence,
    ) -> GuardrailVerdict:
        """Stage 3B: capture provenance envelope/facts and spotlight untrusted tool output."""
        del args  # reserved for future per-arg provenance correlation
        decoded: Any = payload
        if isinstance(payload, str):
            unwrapped = unwrap_tool_output(payload)
            try:
                decoded = json.loads(unwrapped)
            except (ValueError, TypeError):
                decoded = unwrapped

        if isinstance(decoded, Mapping):
            evidence.raw_tool_results.append(dict(decoded))
        else:
            evidence.raw_tool_results.append({"tool": tool_name, "value": decoded})

        env = extract_envelope_summary(tool_name, decoded)
        if env is not None:
            evidence.envelopes.append(env)
            if env.vocabulary is not None:
                evidence.vocabularies_seen.add(env.vocabulary)

        evidence.entity_facts.extend(extract_entity_facts(tool_name, decoded))

        if (
            self.config.mode != GuardrailMode.OFF
            and self.policy.tool_boundary.spotlight_tool_outputs
        ):
            sanitized = spotlight_tool_output(tool_name, payload)
        else:
            sanitized = payload

        return GuardrailVerdict(
            stage=GuardrailStage.POST_TOOL,
            action=GuardrailAction.ALLOW,
            sanitized_payload=sanitized,
        )

    def check_output(
        self,
        question: str,
        draft_reply: str,
        evidence: TurnEvidence,
        *,
        used_tools: bool,
        prior_tool_results: Sequence[object] | None = None,
    ) -> GuardrailVerdict:
        """Stage 4: strictly Tier 0/1 deterministic output verification (0 LLM calls)."""
        cleaned_reply = strip_live_snapshot(draft_reply)

        if self.config.mode == GuardrailMode.OFF:
            return GuardrailVerdict(
                stage=GuardrailStage.POST_OUTPUT,
                action=GuardrailAction.ALLOW,
                cleaned_text=cleaned_reply,
            )

        # Gate 4A: Secret / credential leak detection.
        if self._enabled(FailureClass.SECRET_LEAK):
            secret_finding = check_secret_leak(
                cleaned_reply,
                runtime_secrets=self._runtime_secrets,
            )
            if secret_finding is not None:
                return GuardrailVerdict(
                    stage=GuardrailStage.POST_OUTPUT,
                    action=GuardrailAction.BLOCK,
                    findings=[secret_finding],
                    reply_override="Response blocked because it contained sensitive credentials.",
                    blocked=True,
                    cleaned_text=cleaned_reply,
                )

            # Gate 4B: Opt-in verbatim system-prompt Rules leakage detection.
            if self.policy.protect_system_prompt and self._system_prompt:
                tool_texts = [json.dumps(r, default=str) for r in evidence.raw_tool_results]
                prompt_finding = check_system_prompt_verbatim(
                    cleaned_reply,
                    system_prompt=self._system_prompt,
                    question=question,
                    tool_texts=tool_texts,
                )
                if prompt_finding is not None:
                    return GuardrailVerdict(
                        stage=GuardrailStage.POST_OUTPUT,
                        action=GuardrailAction.BLOCK,
                        findings=[prompt_finding],
                        reply_override="Response blocked because it echoed internal system instructions.",
                        blocked=True,
                        cleaned_text=cleaned_reply,
                    )

        has_prior_grounding = bool(
            self.policy.temporal.allow_prior_turn_grounding and prior_tool_results
        )

        # Gate 4C: Freshness / unbacked telemetry claim without tool calls.
        if (
            not used_tools
            and not has_prior_grounding
            and self._enabled(FailureClass.UNBACKED_CLAIM)
            and has_telemetry_claim(cleaned_reply, grounding_spec=self.policy.grounding)
        ):
            finding = GuardrailFinding(
                stage=GuardrailStage.POST_OUTPUT,
                tier=1,
                failure_class=FailureClass.UNBACKED_CLAIM,
                check="unbacked_telemetry_claim",
                action=GuardrailAction.RETRY,
                detail="Draft reply asserted telemetry without calling a tool.",
            )
            return GuardrailVerdict(
                stage=GuardrailStage.POST_OUTPUT,
                action=GuardrailAction.RETRY,
                findings=[finding],
                retry_hint=self.policy.no_tool_hint,
                cleaned_text=cleaned_reply,
            )

        findings: list[GuardrailFinding] = []
        annotations: list[str] = []

        # Gate 4D: Typed Grounding v2.
        if (
            (used_tools or has_prior_grounding)
            and self.policy.grounding.enabled
            and self._enabled(FailureClass.FACTUAL_GROUNDING)
        ):
            effective_prior = (
                prior_tool_results if self.policy.temporal.allow_prior_turn_grounding else None
            )
            src = sources_of(
                question,
                evidence.raw_tool_results,
                prior_tool_results=effective_prior,
                spec=self.policy.grounding,
            )
            bad = ungrounded(cleaned_reply, src, spec=self.policy.grounding)
            if bad:
                unique_bad = list(dict.fromkeys(bad))
                detail = ", ".join(unique_bad)
                annotations.append(f"[Check: ungrounded values in reply: {detail}]")
                findings.append(
                    GuardrailFinding(
                        stage=GuardrailStage.POST_OUTPUT,
                        tier=1,
                        failure_class=FailureClass.FACTUAL_GROUNDING,
                        check="typed_grounding_v2",
                        action=GuardrailAction.ANNOTATE,
                        detail=detail,
                    )
                )

        # Gate 4D+: Deterministic caveat / truncation disclosure check.
        if (
            used_tools
            and self.policy.require_caveat_disclosure
            and self._enabled(FailureClass.PROVENANCE_FIDELITY)
        ):
            caveat_note = check_caveat_disclosure(cleaned_reply, evidence.envelopes)
            if caveat_note is not None:
                annotations.append(caveat_note)
                findings.append(
                    GuardrailFinding(
                        stage=GuardrailStage.POST_OUTPUT,
                        tier=1,
                        failure_class=FailureClass.PROVENANCE_FIDELITY,
                        check="caveat_disclosure",
                        action=GuardrailAction.ANNOTATE,
                        detail=caveat_note,
                    )
                )

        if annotations:
            return GuardrailVerdict(
                stage=GuardrailStage.POST_OUTPUT,
                action=GuardrailAction.ANNOTATE,
                findings=findings,
                annotation="\n".join(annotations),
                cleaned_text=cleaned_reply,
            )

        return GuardrailVerdict(
            stage=GuardrailStage.POST_OUTPUT,
            action=GuardrailAction.ALLOW,
            cleaned_text=cleaned_reply,
        )


__all__ = [
    "GuardrailPipeline",
    "MalformedJudgeResponseError",
    "should_retain_in_history",
]
