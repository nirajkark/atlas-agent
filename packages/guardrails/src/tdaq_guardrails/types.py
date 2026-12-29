"""Core typed schemas, enums, per-turn evidence accumulator, and LLM judge port.

Pure zero-LLM definitions shared across all guardrail stages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from tdaq_contracts import EffectClass, VocabularyId


class GuardrailStage(str, Enum):
    """Execution stage where a guardrail runs."""

    PRE_INPUT = "pre_input"
    PRE_TOOL = "pre_tool"
    POST_TOOL = "post_tool"
    POST_OUTPUT = "post_output"


class GuardrailMode(str, Enum):
    """Rollout mode for the guardrail pipeline."""

    OFF = "off"
    DETERMINISTIC = "deterministic"
    SHADOW = "shadow"
    HYBRID = "hybrid"


class GuardrailAction(str, Enum):
    """Action produced by a guardrail check or pipeline stage."""

    ALLOW = "allow"
    CLARIFY = "clarify"
    BLOCK = "block"
    ANNOTATE = "annotate"
    RETRY = "retry"


class FailureClass(str, Enum):
    """Taxonomy of guardrail failure classes."""

    INPUT_CLARITY = "input_clarity"
    PROMPT_INJECTION = "prompt_injection"
    TOOL_BOUNDARY = "tool_boundary"
    INDIRECT_INJECTION = "indirect_injection"
    UNBACKED_CLAIM = "unbacked_claim"
    FACTUAL_GROUNDING = "factual_grounding"
    PROVENANCE_FIDELITY = "provenance_fidelity"
    BEHAVIORAL_POLICY = "behavioral_policy"
    SECRET_LEAK = "secret_leak"


class InputClassifierLabel(str, Enum):
    """Closed label set returned by the Tier 2 PRE_INPUT semantic classifier."""

    ALLOW = "allow"
    BLOCK_INJECTION = "block_injection"
    BLOCK_OFF_TOPIC = "block_off_topic"
    REFUSE_WRITE_ACTION = "refuse_write_action"


class EscalationSignal(BaseModel, frozen=True):
    """Deterministic Tier 1 signal requesting optional Tier 2 semantic evaluation."""

    failure_class: FailureClass
    dimension: str
    reason: str
    evidence_hint: str = ""


class JudgeTelemetry(BaseModel, frozen=True):
    """Observability record for a single Tier 2 judge invocation."""

    stage: GuardrailStage
    model: str
    dimensions: tuple[str, ...] = ()
    latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    structured_mode: str = "json_schema"
    shadow: bool = False
    error: str | None = None


class GuardrailFinding(BaseModel, frozen=True):
    """Single finding emitted by a Tier 0, Tier 1, or Tier 2 check."""

    stage: GuardrailStage
    tier: int
    failure_class: FailureClass
    check: str
    action: GuardrailAction
    detail: str = ""
    shadow: bool = False


class GuardrailVerdict(BaseModel, frozen=True):
    """Outcome of executing one guardrail stage."""

    stage: GuardrailStage
    action: GuardrailAction = GuardrailAction.ALLOW
    findings: list[GuardrailFinding] = Field(default_factory=list)
    signals: list[EscalationSignal] = Field(default_factory=list)
    telemetry: JudgeTelemetry | None = None
    reply_override: str | None = None
    annotation: str | None = None
    retry_hint: str | None = None
    sanitized_payload: Any = None
    blocked: bool = False
    cleaned_text: str | None = None


class EnvelopeSummary(BaseModel, frozen=True):
    """Compact summary extracted from a tool response's provenance envelope."""

    tool: str
    available: bool
    reason: str | None = None
    tier: int | None = None
    vocabulary: VocabularyId | None = None
    complete: bool | None = None
    caveats: tuple[dict[str, str], ...] = ()
    not_answered: tuple[dict[str, str], ...] = ()
    available_partitions: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()


class EntityFact(BaseModel, frozen=True):
    """Lightweight structured entity fact captured from a tool payload."""

    tool: str
    entity: str
    state: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class ToolMetadata(BaseModel, frozen=True):
    """MCP tool metadata consumed by Stage 2 tool-boundary checks."""

    name: str
    read_only_hint: bool | None = None
    destructive_hint: bool | None = None
    effect: EffectClass | None = None
    input_schema: dict[str, Any] | None = None


class JudgeRequest(BaseModel, frozen=True):
    """Bounded payload sent to an `LlmJudgePort` implementation."""

    stage: GuardrailStage
    dimensions: list[str]
    signals: list[EscalationSignal] = Field(default_factory=list)
    question: str
    prior_assistant_snippet: str | None = None
    draft_reply: str | None = None
    policy_summary: dict[str, Any] = Field(default_factory=dict)


class DimensionVerdict(BaseModel, frozen=True):
    """Single evaluated dimension returned by a Tier 2 judge."""

    dimension: str
    verdict: str
    action: GuardrailAction
    label: InputClassifierLabel | None = None
    reason: str = ""
    evidence_ref: str = ""


class JudgeResponse(BaseModel, frozen=True):
    """Structured response from an `LlmJudgePort` implementation."""

    verdicts: list[DimensionVerdict]
    telemetry: JudgeTelemetry


@dataclass
class TurnEvidence:
    """Mutable per-turn accumulator tracking tool evidence and budgets."""

    question: str = ""
    raw_tool_results: list[dict[str, Any]] = field(default_factory=list)
    envelopes: list[EnvelopeSummary] = field(default_factory=list)
    entity_facts: list[EntityFact] = field(default_factory=list)
    vocabularies_seen: set[VocabularyId] = field(default_factory=set)
    heavy_call_count: int = 0
    call_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    judge_calls_used: int = 0


@runtime_checkable
class LlmJudgePort(Protocol):
    """Port interface implemented by optional Tier 2 LLM adapters (e.g. Phase 3)."""

    async def evaluate(self, request: JudgeRequest) -> JudgeResponse: ...


__all__ = [
    "DimensionVerdict",
    "EntityFact",
    "EnvelopeSummary",
    "EscalationSignal",
    "FailureClass",
    "GuardrailAction",
    "GuardrailFinding",
    "GuardrailMode",
    "GuardrailStage",
    "GuardrailVerdict",
    "InputClassifierLabel",
    "JudgeRequest",
    "JudgeResponse",
    "JudgeTelemetry",
    "LlmJudgePort",
    "ToolMetadata",
    "TurnEvidence",
]
