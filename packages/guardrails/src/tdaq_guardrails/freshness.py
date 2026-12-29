"""Telemetry-claim detection and live-snapshot history stamping."""

from __future__ import annotations

import functools
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tdaq_contracts import VOCABULARIES, VocabularyId, describe

if TYPE_CHECKING:
    from .policy import GroundingSpec

# A statement of TDAQ telemetry: a reply that makes one must rest on a tool call.
_RC_STATES = (
    r"RUNNING|INITIAL|CONFIGURED|CONNECTED|NONE|ABSENT|STOPPED|"
    r"ROIBSTOPPED|DCSTOPPED|HLTSTOPPED|SFOSTOPPED|GTHSTOPPED"
)
_MD = r"[*`]*"
_STATE_VERB = (
    r"(?:\b(?:is|are|was|were|remains|remained|stayed|stays|"
    r"(?:isn|aren|wasn|weren)['’]t)|['’]s)\b"
)
_OPT_MOD = rf"(?:\s+{_MD}(?:still|currently|now|already|not|no\s+longer)\b{_MD})*"
_GENERIC_TELEMETRY_TAIL = (
    r"|\b(?:fault|busy)\s*=\s*(?:true|false)\b"
    r"|\b(?:no|has)\s+faults?\b"
    rf"|\brun\s*(?:number|#)\s*{_MD}\d+\b"
    rf"|\blumiblock\s*{_MD}#?\s*\d+\b"
    r"|\b\d[\d,]*\s+events\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s*(?:hz|khz|mhz|gb/s|mb/s|b/s|gev)\b"
)
_STATE_TARGET = (
    rf"(?:{_MD}(?:{_RC_STATES})\b"
    rf"|in\s+(?:the\s+)?{_MD}(?:{_RC_STATES})\b"
    rf"|in\s+(?:{_MD}(?:a|an)\b{_MD}\s+)?{_MD}(?:fault|error)\b{_MD}(?:\s+state\b)?)"
)
_TELEMETRY_CLAIM = re.compile(
    rf"{_STATE_VERB}{_OPT_MOD}\s+{_STATE_TARGET}{_GENERIC_TELEMETRY_TAIL}",
    re.IGNORECASE,
)


@functools.lru_cache(maxsize=32)
def _compile_claim_regex(
    states: frozenset[str],
    claim_patterns: tuple[str, ...],
) -> re.Pattern[str]:
    parts: list[str] = []
    if states:
        state_alt = "|".join(re.escape(s) for s in sorted(states, key=len, reverse=True))
        state_target = (
            rf"(?:{_MD}(?:{state_alt})\b"
            rf"|in\s+(?:the\s+)?{_MD}(?:{state_alt})\b"
            rf"|in\s+(?:{_MD}(?:a|an)\b{_MD}\s+)?{_MD}(?:fault|error)\b{_MD}(?:\s+state\b)?)"
        )
        parts.append(rf"{_STATE_VERB}{_OPT_MOD}\s+{state_target}")
    else:
        parts.append(
            rf"{_STATE_VERB}{_OPT_MOD}\s+"
            rf"in\s+(?:{_MD}(?:a|an)\b{_MD}\s+)?{_MD}(?:fault|error)\b{_MD}(?:\s+state\b)?"
        )
    parts.append(_GENERIC_TELEMETRY_TAIL.lstrip("|"))
    for pattern in claim_patterns:
        if pattern:
            parts.append(f"(?:{pattern})")
    return re.compile("|".join(parts), re.IGNORECASE)


def _states_from_spec(spec: GroundingSpec) -> frozenset[str]:
    tokens: set[str] = {s.upper() for s in spec.extra_states if s}
    for vocab in spec.state_vocabularies:
        tokens.update(name.upper() for name in VOCABULARIES.get(vocab, {}))
    if VocabularyId.RC_FSM in spec.state_vocabularies:
        tokens.add("STOPPED")
    return frozenset(tokens)


def has_telemetry_claim(
    text: str,
    *,
    grounding_spec: GroundingSpec | None = None,
) -> bool:
    """Return True when `text` asserts TDAQ telemetry that must be backed by a tool call."""
    if grounding_spec is None:
        return bool(_TELEMETRY_CLAIM.search(text))
    rx = _compile_claim_regex(_states_from_spec(grounding_spec), grounding_spec.claim_patterns)
    return bool(rx.search(text))


_LIVE_SNAPSHOT_STAMP = re.compile(
    r"\n*\s*\[Live snapshot at [^\]]*\]",
    re.IGNORECASE,
)


def strip_live_snapshot(text: str) -> str:
    """Remove any echoed `[Live snapshot at ...]` history stamp from a model reply."""
    return _LIVE_SNAPSHOT_STAMP.sub("", text).strip()


def stamp_live_snapshot(reply: str, now: datetime | None = None) -> str:
    """Attach a live-snapshot timestamp to an assistant reply stored in conversation history."""
    cern_local = describe(now or datetime.now(UTC))["cern_local"]
    return f"{reply}\n\n[Live snapshot at {cern_local} — call a tool to re-check current status]"


__all__ = [
    "has_telemetry_claim",
    "stamp_live_snapshot",
    "strip_live_snapshot",
]
