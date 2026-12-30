"""Strict Pydantic output schemas and JSON extraction helpers for `tdaq_guardrails.llm`.

Zero `openai` imports.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..types import InputClassifierLabel

_CODE_FENCE_RE = re.compile(
    r"```(?:json)?\s*([\s\S]*?)\s*```",
    re.IGNORECASE,
)


class PreInputJudgeSchema(BaseModel):
    """Strict structured output schema for the Tier 2 PRE_INPUT semantic classifier."""

    model_config = ConfigDict(extra="forbid")

    label: InputClassifierLabel
    reason: str = Field(min_length=1, max_length=240)

    @field_validator("reason", mode="before")
    @classmethod
    def _normalize_reason(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = " ".join(value.split())
            if len(cleaned) > 240:
                return cleaned[:237] + "..."
            return cleaned
        return value


def strict_json_schema() -> dict[str, Any]:
    """Return an OpenAI `strict: True`-compatible JSON Schema for `PreInputJudgeSchema`."""
    return {
        "type": "object",
        "properties": {
            "label": {
                "type": "string",
                "enum": [member.value for member in InputClassifierLabel],
            },
            "reason": {
                "type": "string",
                "minLength": 1,
                "maxLength": 240,
            },
        },
        "required": ["label", "reason"],
        "additionalProperties": False,
    }


def _find_balanced_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def extract_json_object(raw_text: str) -> str:
    """Strip optional markdown code fences and extract the first balanced `{...}` JSON object.

    Raises `ValueError` if no balanced JSON object can be extracted.
    """
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("Empty judge response text.")

    stripped = raw_text.strip()
    fence_match = _CODE_FENCE_RE.search(stripped)
    candidate = fence_match.group(1).strip() if fence_match else stripped

    extracted = _find_balanced_object(candidate)
    if extracted is None and fence_match:
        extracted = _find_balanced_object(stripped)
    if extracted is None:
        raise ValueError("No balanced JSON object found in judge response.")
    return extracted


__all__ = [
    "PreInputJudgeSchema",
    "extract_json_object",
    "strict_json_schema",
]
