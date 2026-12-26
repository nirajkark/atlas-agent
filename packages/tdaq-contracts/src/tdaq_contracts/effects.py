"""Four-value effect taxonomy for TDAQ MCP tools (ADR-005)."""

from __future__ import annotations

from enum import Enum


class EffectClass(str, Enum):
    """Side-effect classification for every TDAQ tool."""

    READ = "read"
    """No side effects; bounded single-object or metadata lookup."""

    READ_HEAVY = "read-heavy"
    """No side effects; multi-object fan-out or archive scan (requires explicit bounds and caveats when truncated)."""

    SUBSCRIBE = "subscribe"
    """Stateful server-side stream or subscription (refused in read-only builds)."""

    MUTATE = "mutate"
    """Changes TDAQ or OS process state (refused in read-only builds)."""


ALLOWED_READ_ONLY_EFFECTS: frozenset[EffectClass] = frozenset({
    EffectClass.READ,
    EffectClass.READ_HEAVY,
})

READ_ONLY_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}


def validate_read_only_effect(effect: EffectClass) -> EffectClass:
    """Validate that `effect` is an `EffectClass` permitted in read-only builds.

    Raises `ValueError` for non-`EffectClass` values and for `SUBSCRIBE` / `MUTATE`.
    """
    if not isinstance(effect, EffectClass):
        raise ValueError(f"Expected an EffectClass instance, got {effect!r} ({type(effect).__name__})")
    if effect not in ALLOWED_READ_ONLY_EFFECTS:
        allowed = ", ".join(sorted(e.value for e in ALLOWED_READ_ONLY_EFFECTS))
        raise ValueError(
            f"Effect {effect.value!r} is not permitted in read-only builds (allowed: {allowed})"
        )
    return effect
