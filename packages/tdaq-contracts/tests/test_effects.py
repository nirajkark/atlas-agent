"""Tests for the four-value TDAQ effect taxonomy (ADR-005)."""

import pytest

from tdaq_contracts import (
    ALLOWED_READ_ONLY_EFFECTS,
    READ_ONLY_ANNOTATIONS,
    EffectClass,
    validate_read_only_effect,
)


def test_effect_class_four_values():
    assert [e.value for e in EffectClass] == ["read", "read-heavy", "subscribe", "mutate"]
    assert EffectClass.READ == "read"
    assert EffectClass.READ_HEAVY == "read-heavy"
    assert EffectClass.SUBSCRIBE == "subscribe"
    assert EffectClass.MUTATE == "mutate"


def test_allowed_read_only_effects():
    assert ALLOWED_READ_ONLY_EFFECTS == frozenset({EffectClass.READ, EffectClass.READ_HEAVY})


def test_validate_read_only_effect_accepts_read_and_read_heavy():
    assert validate_read_only_effect(EffectClass.READ) is EffectClass.READ
    assert validate_read_only_effect(EffectClass.READ_HEAVY) is EffectClass.READ_HEAVY


@pytest.mark.parametrize("bad_effect", [EffectClass.SUBSCRIBE, EffectClass.MUTATE, "read", None, 123])
def test_validate_read_only_effect_rejects_non_readonly_and_invalid(bad_effect):
    with pytest.raises(ValueError):
        validate_read_only_effect(bad_effect)  # type: ignore[arg-type]


def test_read_only_annotations_has_all_four_mcp_hints():
    assert READ_ONLY_ANNOTATIONS == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    }
