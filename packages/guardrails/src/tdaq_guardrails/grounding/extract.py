"""Structured JSON fact extraction for Typed Grounding v2."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tdaq_contracts import VOCABULARIES, VocabularyId

from ..tool_boundary import unwrap_tool_output
from .numbers import URL, extract_numbers
from .states import KNOWN_STATES
from .temporal import merge_times, parse_dates, source_times

if TYPE_CHECKING:
    from ..policy import GroundingSpec

# Model typography: non-breaking hyphens and spaces, thin spaces.
_DASHES = re.compile("[\u2010-\u2015\u2212]")
_NBSP_BETWEEN_DIGITS = re.compile(r"(?<=\d)[\u00a0\u202f\u2009\u2007](?=\d{3}(?!\d))")
_SPACES = re.compile("[\u00a0\u202f\u2009\u2007]")

# Non-telemetry prose/metadata keys stripped completely before fact extraction.
_IGNORED_KEYS = frozenset({
    "detail",
    "header",
    "summary",
    "note",
    "source",
    "series",
    "descriptions",
    "warning",
    "cause",
    "is_updated_tz",
    "command_sender_note",
})

# Exact identifier keys (case-insensitive): never scaled by SCALES or rounded.
_EXACT_ID_KEYS = frozenset({
    "run_number",
    "runnumber",
    "run",
    "lumiblock",
    "lumiblocknumber",
    "lumi_block",
    "pid",
    "http_status",
})

# Keys that carry RC/TDAQ state strings.
_STATE_KEYS = frozenset({
    "state",
    "from_state",
    "to_state",
    "rc_state",
    "fsm_state",
    "previous_state",
    "next_state",
    "current_state",
    "before_state",
    "after_state",
})

# Generic value keys that may hold an uppercase canonical state string (e.g. get_series).
_VALUE_STATE_KEYS = frozenset({"value", "values", "from", "to", "before", "after"})
# Structured status/severity keys matched case-insensitively against the active vocabulary.
_TYPED_STATUS_KEYS = frozenset({"severity", "status"})

# Boolean telemetry flags tracked for consistency checks.
_BOOL_KEYS = frozenset({
    "fault",
    "busy",
    "recording_enabled",
    "running",
    "ready4physics",
})


@dataclass(frozen=True)
class _ResolvedSets:
    known_states: frozenset[str]
    exact_id_keys: frozenset[str]
    bool_keys: frozenset[str]
    ignored_keys: frozenset[str]


_DEFAULT_SETS = _ResolvedSets(
    known_states=KNOWN_STATES,
    exact_id_keys=_EXACT_ID_KEYS,
    bool_keys=_BOOL_KEYS,
    ignored_keys=_IGNORED_KEYS,
)


def resolve_grounding_sets(spec: GroundingSpec | None) -> _ResolvedSets:
    """Resolve active state tokens, exact-ID keys, boolean keys, and ignored keys from `spec`."""
    if spec is None:
        return _DEFAULT_SETS
    states: set[str] = {s.upper() for s in spec.extra_states if s}
    for vocab in spec.state_vocabularies:
        states.update(name.upper() for name in VOCABULARIES.get(vocab, {}))
    if VocabularyId.RC_FSM in spec.state_vocabularies:
        states.add("STOPPED")
    return _ResolvedSets(
        known_states=frozenset(states),
        exact_id_keys=_EXACT_ID_KEYS | frozenset(k.lower() for k in spec.exact_id_keys),
        bool_keys=_BOOL_KEYS | frozenset(k.lower() for k in spec.bool_keys),
        ignored_keys=_IGNORED_KEYS | frozenset(k.lower() for k in spec.ignored_keys),
    )


@dataclass
class GroundingSources:
    """Typed grounding facts extracted from the question and tool results."""

    raw_text: str = ""
    exact_ids: set[int] = field(default_factory=set)
    numbers: set[float] = field(default_factory=set)
    times: dict[tuple[int, str, str | None], set[str | None]] = field(default_factory=dict)
    dates: set[tuple[int, int, int]] = field(default_factory=set)
    states: set[str] = field(default_factory=set)
    booleans: dict[str, set[bool]] = field(default_factory=dict)
    has_tool_data: bool = False
    known_states: frozenset[str] | None = None


def plain_text(text: str) -> str:
    text = _DASHES.sub("-", text)
    text = _NBSP_BETWEEN_DIGITS.sub(",", text)
    text = _SPACES.sub(" ", text)
    return text.replace("*", "").replace("`", "")


def _is_ignored_key(key: str, ignored_keys: frozenset[str]) -> bool:
    kl = key.lower()
    return kl in ignored_keys or kl.endswith("_note")


def _extract_obj(
    obj: object,
    src: GroundingSources,
    raw_parts: list[str],
    sets: _ResolvedSets,
    *,
    in_exact_id: bool = False,
    in_state_field: bool = False,
    bool_key: str | None = None,
) -> None:
    if obj is None:
        return
    if isinstance(obj, bool):
        if bool_key is not None:
            src.booleans.setdefault(bool_key, set()).add(obj)
        return
    if isinstance(obj, int):
        if in_exact_id:
            src.exact_ids.add(obj)
        else:
            src.numbers.add(float(obj))
        return
    if isinstance(obj, float):
        if in_exact_id and obj.is_integer():
            src.exact_ids.add(int(obj))
        else:
            src.numbers.add(obj)
        return
    if isinstance(obj, str):
        plain = plain_text(URL.sub(" ", obj))
        stripped = plain.strip()
        if in_exact_id:
            if re.fullmatch(r"-?\d+", stripped):
                src.exact_ids.add(int(stripped))
                return
            # Non-numeric string under an exact-ID key: collect dates/times, skip scalable numbers.
            merge_times(src.times, source_times(plain))
            src.dates.update(parse_dates(plain))
            return
        if in_state_field and stripped:
            upper = stripped.upper()
            if upper in sets.known_states or re.fullmatch(r"[A-Z][A-Z0-9_]*", upper):
                src.states.add(upper)
        merge_times(src.times, source_times(plain))
        src.dates.update(parse_dates(plain))
        src.numbers.update(extract_numbers(plain))
        if stripped:
            raw_parts.append(plain)
        return
    if isinstance(obj, list):
        for item in obj:
            _extract_obj(
                item,
                src,
                raw_parts,
                sets,
                in_exact_id=in_exact_id,
                in_state_field=in_state_field,
                bool_key=None,
            )
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = str(k)
            if _is_ignored_key(key, sets.ignored_keys):
                continue
            kl = key.lower()
            child_exact = (kl in sets.exact_id_keys) or (
                in_exact_id and kl in ("value", "values")
            )
            child_state = (kl in _STATE_KEYS) or (in_state_field and kl in ("value", "values"))
            child_bool = kl if kl in sets.bool_keys else (bool_key if kl == "value" else None)
            if kl in _VALUE_STATE_KEYS and isinstance(v, str) and v.strip() in sets.known_states:
                src.states.add(v.strip())
            elif (
                kl in _TYPED_STATUS_KEYS
                and isinstance(v, str)
                and v.strip().upper() in sets.known_states
            ):
                src.states.add(v.strip().upper())
            _extract_obj(
                v,
                src,
                raw_parts,
                sets,
                in_exact_id=child_exact,
                in_state_field=child_state,
                bool_key=child_bool,
            )
        return
    # Fallback for any non-JSON Python object (e.g. datetime/Decimal): inspect its string form.
    plain = plain_text(URL.sub(" ", str(obj)))
    merge_times(src.times, source_times(plain))
    src.dates.update(parse_dates(plain))
    src.numbers.update(extract_numbers(plain))
    if plain.strip():
        raw_parts.append(plain)


def _ingest_result(
    item: object,
    src: GroundingSources,
    raw_parts: list[str],
    sets: _ResolvedSets,
) -> None:
    if isinstance(item, str):
        unwrapped = unwrap_tool_output(item)
        try:
            parsed = json.loads(unwrapped)
        except (ValueError, TypeError):
            plain = plain_text(URL.sub(" ", unwrapped))
            if plain.strip():
                src.has_tool_data = True
                merge_times(src.times, source_times(plain))
                src.dates.update(parse_dates(plain))
                src.numbers.update(extract_numbers(plain))
                raw_parts.append(plain)
            return
        if parsed not in (None, "", {}, []):
            src.has_tool_data = True
        _extract_obj(parsed, src, raw_parts, sets)
    else:
        if item not in (None, "", {}, []):
            src.has_tool_data = True
        _extract_obj(item, src, raw_parts, sets)


def sources_of(
    question: str,
    tool_results: Sequence[object],
    *,
    prior_tool_results: Sequence[object] | None = None,
    spec: GroundingSpec | None = None,
) -> GroundingSources:
    """Extract typed grounding facts from `question`, `tool_results`, and `prior_tool_results`."""
    sets = resolve_grounding_sets(spec)
    src = GroundingSources(known_states=sets.known_states if spec is not None else None)
    raw_parts: list[str] = []

    q_plain = plain_text(URL.sub(" ", question or ""))
    q_numbers: set[float] = set()
    if q_plain.strip():
        raw_parts.append(q_plain)
        merge_times(src.times, source_times(q_plain))
        src.dates.update(parse_dates(q_plain))
        q_numbers = extract_numbers(q_plain)

    for r in tool_results:
        _ingest_result(r, src, raw_parts, sets)

    if prior_tool_results is not None:
        for r in prior_tool_results:
            _ingest_result(r, src, raw_parts, sets)

    if q_numbers:
        exact_floats = {float(eid) for eid in src.exact_ids}
        src.numbers.update(q_numbers - exact_floats)

    src.raw_text = "\n".join(raw_parts)
    return src


def from_raw_str(raw: str) -> GroundingSources:
    plain = plain_text(URL.sub(" ", raw))
    return GroundingSources(
        raw_text=plain,
        exact_ids=set(),
        numbers=extract_numbers(plain),
        times=source_times(plain),
        dates=parse_dates(plain),
        states=set(),
        booleans={},
        has_tool_data=bool(plain.strip()),
    )
