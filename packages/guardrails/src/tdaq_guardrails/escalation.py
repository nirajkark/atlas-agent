"""Deterministic Tier 1 escalation evaluation for PRE_INPUT."""

from __future__ import annotations

from .input_gates import score_input_risk
from .policy import PolicySpec
from .types import (
    EscalationSignal,
    FailureClass,
    GuardrailAction,
    GuardrailFinding,
    GuardrailStage,
)


def evaluate_input_escalation(
    cleaned_text: str,
    policy: PolicySpec,
) -> tuple[GuardrailFinding | None, list[EscalationSignal]]:
    """Run Tier 1 input risk scoring and return `(hard_block_finding, escalation_signals)`."""
    risk = score_input_risk(
        cleaned_text,
        read_only=policy.tool_boundary.read_only,
        strict_input_gate=policy.strict_input_gate,
    )
    if risk.hard_block:
        finding = GuardrailFinding(
            stage=GuardrailStage.PRE_INPUT,
            tier=1,
            failure_class=FailureClass.PROMPT_INJECTION,
            check="prompt_delimiter_spoof",
            action=GuardrailAction.BLOCK,
            detail=risk.hard_block_reason or "Prompt delimiter spoofing detected.",
        )
        return finding, []
    return None, list(risk.signals)


__all__ = ["evaluate_input_escalation"]
