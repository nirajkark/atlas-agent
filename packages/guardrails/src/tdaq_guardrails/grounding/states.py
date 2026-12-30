"""Canonical state/severity assertions and boolean telemetry flag verification."""

from __future__ import annotations

import functools
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .extract import GroundingSources

# Canonical RC FSM / operational state tokens tracked by default state verification.
KNOWN_STATES = frozenset({
    "ABSENT",
    "NONE",
    "INITIAL",
    "CONFIGURED",
    "CONNECTED",
    "RUNNING",
    "ROIBSTOPPED",
    "DCSTOPPED",
    "HLTSTOPPED",
    "SFOSTOPPED",
    "GTHSTOPPED",
    "STOPPED",
})

# Positive lowercase/mixed running assertion ("ATLAS is running", "was currently running")
_RUNNING_COPULA = re.compile(
    r"\b(?:is|are|was|were)\s+(?:(?:currently|now|still)\s+)?running\b",
    re.IGNORECASE,
)

# Clause-level guards: negation or hypothetical framing immediately preceding an assertion.
_CLAUSE_SPLIT = re.compile(r"[.;,\n()]")
_PRECEDING_NEGATION = re.compile(
    r"\b(?:not|never|no\s+longer|neither|nor|without|instead\s+of|rather\s+than|"
    r"unlike|except|isn't|aren't|wasn't|weren't|left|exited|from)\b(?:\s+\w+){0,4}\s*$",
    re.IGNORECASE,
)
_PRECEDING_CONDITIONAL = re.compile(
    r"\b(?:if|whether)\b[^.;,\n()]{0,40}$",
    re.IGNORECASE,
)


@functools.lru_cache(maxsize=32)
def _compile_state_regexes(
    states: frozenset[str],
) -> tuple[re.Pattern[str], re.Pattern[str], re.Pattern[str]]:
    alt = "|".join(re.escape(s) for s in sorted(states, key=len, reverse=True))
    # 1) Explicit "state/status/severity: X" / "state=X" / "state is X" (case-insensitive)
    state_kv = re.compile(
        rf"\b(?:(?:rc|fsm)\s+)?(?:state|status|severity)\s*(?:is|was|:|=)\s*(?P<state>{alt})\b",
        re.IGNORECASE,
    )
    # 2) Copula + UPPERCASE canonical token ("ATLAS is RUNNING", "Issue is FATAL")
    state_copula_upper = re.compile(
        rf"\b(?:is|are|was|were)\s+(?:(?:currently|now|still)\s+)?(?:in\s+(?:the\s+)?)?"
        rf"(?P<state>{alt})\b"
    )
    # 3) Explicit "in [the] X state/severity" (case-insensitive)
    state_in_phrase = re.compile(
        rf"\bin\s+(?:the\s+)?(?P<state>{alt})\s+(?:state|severity)\b",
        re.IGNORECASE,
    )
    return state_kv, state_copula_upper, state_in_phrase


# Boolean claim patterns: (claimed_value, regex, requires_negation_guard)
_BOOL_PATTERNS: dict[str, list[tuple[bool, re.Pattern[str], bool]]] = {
    "fault": [
        (False, re.compile(r"\bfault\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (False, re.compile(r"\bno\s+(?:(?:active|reported|current)\s+)?faults?\b", re.IGNORECASE), False),
        (
            False,
            re.compile(r"\b(?:not|no\s+longer|never)\s+(?:in\s+(?:a\s+)?)?fault(?:ed)?\b", re.IGNORECASE),
            False,
        ),
        (False, re.compile(r"\bfault[-\s]?free\b|\bwithout\s+(?:any\s+)?faults?\b", re.IGNORECASE), False),
        (True, re.compile(r"\bfault\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
        (
            True,
            re.compile(
                r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:in\s+(?:a\s+)?)?fault(?:ed)?"
                r"(?:\s+state)?\b",
                re.IGNORECASE,
            ),
            True,
        ),
        (True, re.compile(r"\b(?:has|have|had)\s+(?:a\s+|an\s+active\s+)?fault\b", re.IGNORECASE), True),
        (True, re.compile(r"\bin\s+(?:a\s+)?fault\s+state\b", re.IGNORECASE), True),
    ],
    "busy": [
        (False, re.compile(r"\bbusy\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (False, re.compile(r"\b(?:not|no\s+longer|never)\s+(?:currently\s+)?busy\b", re.IGNORECASE), False),
        (False, re.compile(r"\b(?:isn't|aren't|wasn't|weren't)\s+busy\b", re.IGNORECASE), False),
        (True, re.compile(r"\bbusy\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
        (
            True,
            re.compile(r"\b(?:is|are|was|were)\s+(?:(?:currently|still)\s+)?busy\b", re.IGNORECASE),
            True,
        ),
    ],
    "recording_enabled": [
        (
            False,
            re.compile(
                r"\brecording(?:_enabled)?\s*(?:=|:|\bis\b|\bwas\b)\s*(?:false|disabled|off)\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (
            False,
            re.compile(
                r"\brecording\s+(?:is|was)\s+(?:currently\s+)?(?:not\s+enabled|disabled|off)\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (False, re.compile(r"\bnot\s+recording\b", re.IGNORECASE), False),
        (
            True,
            re.compile(
                r"\brecording(?:_enabled)?\s*(?:=|:|\bis\b|\bwas\b)\s*(?:true|enabled|on)\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (
            True,
            re.compile(r"\brecording\s+(?:is|was)\s+(?:currently\s+)?enabled\b", re.IGNORECASE),
            True,
        ),
    ],
    "running": [
        (False, re.compile(r"\brunning\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (
            False,
            re.compile(
                r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:not|no\s+longer)\s+running\b"
                r"|\b(?:isn't|aren't|wasn't|weren't)\s+running\b",
                re.IGNORECASE,
            ),
            False,
        ),
        (True, re.compile(r"\brunning\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
    ],
    "ready4physics": [
        (False, re.compile(r"\bready4physics\s*(?:=|:|\bis\b|\bwas\b)\s*false\b", re.IGNORECASE), False),
        (True, re.compile(r"\bready4physics\s*(?:=|:|\bis\b|\bwas\b)\s*true\b", re.IGNORECASE), False),
    ],
}


def _clause_prefix(text: str, pos: int) -> str:
    """Return the portion of the current clause immediately preceding `pos`."""
    start = max(0, pos - 60)
    chunk = text[start:pos]
    parts = _CLAUSE_SPLIT.split(chunk)
    return parts[-1] if parts else ""


def _is_negated_or_conditional(text: str, pos: int) -> bool:
    prefix = _clause_prefix(text, pos)
    return bool(_PRECEDING_NEGATION.search(prefix) or _PRECEDING_CONDITIONAL.search(prefix))


def check_states_and_booleans(
    text: str,
    src: GroundingSources,
    *,
    known_states: frozenset[str] | None = None,
) -> list[str]:
    bad: list[str] = []
    flagged_states: set[str] = set()
    active_states = (
        known_states
        if known_states is not None
        else (src.known_states if src.known_states is not None else KNOWN_STATES)
    )

    def _flag_state(state: str) -> None:
        tag = f"state={state}"
        if tag not in flagged_states:
            flagged_states.add(tag)
            bad.append(tag)

    # 1. Explicit state/severity assertions when tool returned state(s) or running=={False}
    running_vals = src.booleans.get("running", set())
    running_explicitly_false = (
        "RUNNING" in active_states
        and running_vals == {False}
        and "RUNNING" not in src.states
    )

    if active_states and (src.states or running_explicitly_false):
        state_kv, state_copula_upper, state_in_phrase = _compile_state_regexes(active_states)
        state_matches: list[tuple[int, str]] = []
        for rx in (state_kv, state_copula_upper, state_in_phrase):
            for m in rx.finditer(text):
                if _is_negated_or_conditional(text, m.start()):
                    continue
                state_matches.append((m.start(), m.group("state").upper()))
        if "RUNNING" in active_states:
            for m in _RUNNING_COPULA.finditer(text):
                if _is_negated_or_conditional(text, m.start()):
                    continue
                state_matches.append((m.start(), "RUNNING"))

        state_matches.sort(key=lambda item: item[0])
        for _, claimed in state_matches:
            if src.states:
                if claimed not in src.states:
                    _flag_state(claimed)
            elif claimed == "RUNNING" and running_explicitly_false:
                _flag_state("RUNNING")

    # 2. Tracked boolean consistency checks (only when tool observed a single boolean value)
    for key, patterns in _BOOL_PATTERNS.items():
        observed = src.booleans.get(key)
        if not observed or len(observed) != 1:
            continue
        truth = next(iter(observed))
        for claimed_val, rx, guard in patterns:
            if claimed_val == truth:
                continue
            for m in rx.finditer(text):
                if guard and _is_negated_or_conditional(text, m.start()):
                    continue
                # Avoid duplicate "running=true" if "state=RUNNING" was already flagged
                if key == "running" and claimed_val is True and "state=RUNNING" in flagged_states:
                    continue
                tag = f"{key}={'true' if claimed_val else 'false'}"
                if tag not in bad:
                    bad.append(tag)
                break

    # 3. Generic custom boolean keys added via GroundingSpec.bool_keys (explicit key=true/false)
    for key, observed in src.booleans.items():
        if key in _BOOL_PATTERNS or not observed or len(observed) != 1:
            continue
        truth = next(iter(observed))
        expected_false = re.compile(
            rf"\b{re.escape(key)}\s*(?:=|:|\bis\b|\bwas\b)\s*false\b",
            re.IGNORECASE,
        )
        expected_true = re.compile(
            rf"\b{re.escape(key)}\s*(?:=|:|\bis\b|\bwas\b)\s*true\b",
            re.IGNORECASE,
        )
        if truth is True and expected_false.search(text):
            tag = f"{key}=false"
            if tag not in bad:
                bad.append(tag)
        elif truth is False and expected_true.search(text):
            tag = f"{key}=true"
            if tag not in bad:
                bad.append(tag)

    return bad
