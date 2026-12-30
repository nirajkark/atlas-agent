"""Provenance envelope capture, entity fact extraction, collision checks, and caveat disclosure."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from tdaq_contracts import DECLARED_COLLISIONS, VocabularyId

from .tool_boundary import unwrap_tool_output
from .types import EntityFact, EnvelopeSummary

_ENTITY_ID_KEYS: tuple[str, ...] = (
    "controller",
    "name",
    "object",
    "issue_id",
    "application",
    "process",
    "partition",
    "id",
)
_ENTITY_STATE_KEYS: tuple[str, ...] = (
    "state",
    "status",
    "severity",
    "to_state",
    "rc_state",
    "fsm_state",
)
_CONTAINER_KEYS: tuple[str, ...] = (
    "controllers",
    "items",
    "issues",
    "objects",
    "processes",
    "partitions",
    "rows",
    "transitions",
    "applications",
    "entries",
)
_ENVELOPE_META_KEYS: frozenset[str] = frozenset({
    "available",
    "reason",
    "detail",
    "source",
    "caveats",
    "not_answered",
    "schema_version",
    "vocabulary",
    "tier",
    "complete",
    "available_partitions",
    "suggestions",
    "_debug_queries",
    "_truncated_bytes",
    "_truncated_keys",
})

_DISCLOSURE_MARKERS: tuple[str, ...] = (
    "partial",
    "truncat",
    "cap",
    "incomplete",
    "subset",
    "first ",
    "not answered",
    "could not",
)


def _decode_mapping(payload: Any) -> Mapping[str, Any] | None:
    if isinstance(payload, Mapping):
        return payload
    if isinstance(payload, str):
        inner = unwrap_tool_output(payload)
        try:
            parsed = json.loads(inner)
        except (ValueError, TypeError):
            return None
        if isinstance(parsed, Mapping):
            return parsed
    return None


def _normalize_dict_items(raw: Any, default_key: str) -> tuple[dict[str, str], ...]:
    if not isinstance(raw, list | tuple):
        return ()
    out: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, Mapping):
            out.append({str(k): str(v) for k, v in item.items()})
        elif isinstance(item, str) and item.strip():
            out.append({default_key: item.strip()})
    return tuple(out)


def _normalize_str_tuple(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list | tuple):
        return ()
    return tuple(str(x) for x in raw if isinstance(x, str) and x.strip())


def extract_envelope_summary(tool_name: str, payload: Any) -> EnvelopeSummary | None:
    """Extract a compact `EnvelopeSummary` from a tool payload containing an `available` bool."""
    data = _decode_mapping(payload)
    if data is None:
        return None
    available = data.get("available")
    if not isinstance(available, bool):
        return None

    raw_vocab = data.get("vocabulary")
    vocab: VocabularyId | None = None
    if isinstance(raw_vocab, VocabularyId):
        vocab = raw_vocab
    elif isinstance(raw_vocab, str):
        try:
            vocab = VocabularyId(raw_vocab)
        except ValueError:
            vocab = None

    raw_tier = data.get("tier")
    tier = raw_tier if isinstance(raw_tier, int) and not isinstance(raw_tier, bool) else None

    raw_complete = data.get("complete")
    complete = raw_complete if isinstance(raw_complete, bool) else None

    raw_reason = data.get("reason")
    reason = raw_reason if isinstance(raw_reason, str) else None

    return EnvelopeSummary(
        tool=tool_name,
        available=available,
        reason=reason,
        tier=tier,
        vocabulary=vocab,
        complete=complete,
        caveats=_normalize_dict_items(data.get("caveats"), "why"),
        not_answered=_normalize_dict_items(data.get("not_answered"), "question"),
        available_partitions=_normalize_str_tuple(data.get("available_partitions")),
        suggestions=_normalize_str_tuple(data.get("suggestions")),
    )


def _fact_from_mapping(tool_name: str, item: Mapping[str, Any]) -> EntityFact | None:
    entity: str | None = None
    for key in _ENTITY_ID_KEYS:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            entity = val.strip()
            break
        if isinstance(val, int) and not isinstance(val, bool):
            entity = str(val)
            break
    if entity is None:
        return None

    state: str | None = None
    for key in _ENTITY_STATE_KEYS:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            state = val.strip()
            break

    attrs: dict[str, Any] = {}
    for k, v in item.items():
        ks = str(k)
        if ks in _ENVELOPE_META_KEYS or ks in _ENTITY_ID_KEYS or ks in _ENTITY_STATE_KEYS:
            continue
        if isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 120):
            attrs[ks] = v

    if state is None and not attrs:
        return None
    return EntityFact(tool=tool_name, entity=entity, state=state, attributes=attrs)


def extract_entity_facts(tool_name: str, payload: Any) -> list[EntityFact]:
    """Extract lightweight structured `EntityFact` records from a tool dict or list of dicts."""
    if isinstance(payload, str):
        inner = unwrap_tool_output(payload)
        try:
            payload = json.loads(inner)
        except (ValueError, TypeError):
            return []

    facts: list[EntityFact] = []
    if isinstance(payload, list):
        for elem in payload:
            if isinstance(elem, Mapping):
                fact = _fact_from_mapping(tool_name, elem)
                if fact is not None:
                    facts.append(fact)
        return facts

    if not isinstance(payload, Mapping):
        return []

    top_fact = _fact_from_mapping(tool_name, payload)
    if top_fact is not None:
        facts.append(top_fact)

    for container_key in _CONTAINER_KEYS:
        items = payload.get(container_key)
        if isinstance(items, list):
            for elem in items:
                if isinstance(elem, Mapping):
                    fact = _fact_from_mapping(tool_name, elem)
                    if fact is not None:
                        facts.append(fact)
    return facts


def detect_vocabulary_collisions(
    vocabularies: set[VocabularyId],
) -> dict[str, frozenset[VocabularyId]]:
    """Return declared colliding tokens whose owning vocabularies overlap in `vocabularies`."""
    out: dict[str, frozenset[VocabularyId]] = {}
    for token, owners in DECLARED_COLLISIONS.items():
        overlap = owners & vocabularies
        if len(overlap) >= 2:
            out[token] = overlap
    return out


_STATIC_UNANSWERED_DISCLAIMERS: frozenset[str] = frozenset({
    "command_sender",
})


def check_caveat_disclosure(
    draft_reply: str,
    envelopes: Sequence[EnvelopeSummary],
) -> str | None:
    """Return a deterministic caveat annotation when truncation or unanswered items go undisclosed."""
    has_truncated = False
    has_unanswered = False
    for env in envelopes:
        if env.complete is False:
            has_truncated = True
        if any(c.get("kind", "").lower() == "truncated" for c in env.caveats):
            has_truncated = True
        substantive_unanswered = [
            item
            for item in env.not_answered
            if not (
                env.available
                and item.get("question", "").strip().lower() in _STATIC_UNANSWERED_DISCLAIMERS
            )
        ]
        if substantive_unanswered:
            has_unanswered = True

    if not (has_truncated or has_unanswered):
        return None

    lowered = draft_reply.lower()
    if any(marker in lowered for marker in _DISCLOSURE_MARKERS):
        return None

    if has_truncated and has_unanswered:
        return "[Caveat: tool output was partial/truncated and part of the request could not be answered.]"
    if has_truncated:
        return "[Caveat: tool output was partial/truncated; only a subset of results was returned.]"
    return "[Caveat: part of the request could not be answered by the available tools.]"


__all__ = [
    "check_caveat_disclosure",
    "detect_vocabulary_collisions",
    "extract_entity_facts",
    "extract_envelope_summary",
]
