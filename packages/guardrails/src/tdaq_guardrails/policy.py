"""Declarative guardrail policy specifications and runtime configuration."""

from __future__ import annotations

from pydantic import BaseModel, Field

from tdaq_contracts import ALLOWED_READ_ONLY_EFFECTS, EffectClass, VocabularyId

from .types import FailureClass, GuardrailAction, GuardrailMode


class TemporalPolicy(BaseModel, frozen=True):
    """Time-window, timezone, and freshness rules for a service profile."""

    require_explicit_timezone: bool = False
    max_window_seconds: int | None = None
    allow_prior_turn_grounding: bool = False
    stamp_live_snapshot: bool = False


class GroundingSpec(BaseModel, frozen=True):
    """Declarative Typed Grounding v2 configuration for a service profile."""

    enabled: bool = True
    state_vocabularies: tuple[VocabularyId, ...] = (VocabularyId.RC_FSM,)
    extra_states: frozenset[str] = frozenset()
    exact_id_keys: frozenset[str] = frozenset()
    bool_keys: frozenset[str] = frozenset()
    ignored_keys: frozenset[str] = frozenset()
    claim_patterns: tuple[str, ...] = ()


class ToolBoundarySpec(BaseModel, frozen=True):
    """Stage 2 and Stage 3B tool-execution boundary policy."""

    read_only: bool = True
    allowed_effects: frozenset[EffectClass] = ALLOWED_READ_ONLY_EFFECTS
    heavy_tools: frozenset[str] = frozenset()
    max_heavy_calls_per_turn: int = 4
    max_duplicate_calls: int = 2
    validate_required_args: bool = True
    spotlight_tool_outputs: bool = True


class BehavioralRule(BaseModel, frozen=True):
    """Declarative behavioral rule (runway for docs & future Tier 2 checks)."""

    id: str
    description: str
    trigger_patterns: tuple[str, ...] = ()
    allowed_exceptions: str = ""
    action_on_violation: GuardrailAction = GuardrailAction.RETRY


class PolicySpec(BaseModel, frozen=True):
    """Service-level declarative guardrail policy consumed by `GuardrailPipeline`."""

    service_id: str
    source_name: str
    scope_description: str
    out_of_scope_redirects: tuple[str, ...] = ()
    no_tool_hint: str
    malformed_hint: str = "Use exact tool names and valid JSON arguments."
    max_retries: int = 2
    max_input_chars: int = 4000
    max_input_lines: int = 60
    enable_pasted_table_gate: bool = True
    strict_input_gate: bool = False
    protect_system_prompt: bool = False
    temporal: TemporalPolicy = Field(default_factory=TemporalPolicy)
    grounding: GroundingSpec = Field(default_factory=GroundingSpec)
    tool_boundary: ToolBoundarySpec = Field(default_factory=ToolBoundarySpec)
    behavioral_rules: tuple[BehavioralRule, ...] = ()
    require_caveat_disclosure: bool = True
    require_unavailability_fidelity: bool = True


class GuardrailConfig(BaseModel, frozen=True):
    """Runtime execution configuration for `GuardrailPipeline`."""

    mode: GuardrailMode = GuardrailMode.DETERMINISTIC
    judge_model: str = "gpt-oss-20b"
    judge_timeout_s: float = 8.0
    max_judge_calls_per_turn: int = 1
    max_judge_input_tokens: int = 1200
    max_judge_output_tokens: int = 160
    fail_closed_on_gateway_error: bool = False
    enabled_failure_classes: frozenset[FailureClass] = frozenset(FailureClass)


__all__ = [
    "BehavioralRule",
    "GroundingSpec",
    "GuardrailConfig",
    "PolicySpec",
    "TemporalPolicy",
    "ToolBoundarySpec",
]
