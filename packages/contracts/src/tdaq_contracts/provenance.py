"""Uniform Provenance Envelope v1.0 for TDAQ tool responses."""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .vocabularies import VocabularyId


class Instant(BaseModel):
    """A timestamp expressed in both CERN local time and UTC."""

    cern_local: str
    utc: str


class Caveat(BaseModel):
    """Structured caveat describing truncation, staleness, or methodological limits."""

    kind: str
    why: str


class UnansweredItem(BaseModel):
    """Part of a user query that this tool could not answer and why."""

    question: str
    why: str


class ProvenanceEnvelope(BaseModel):
    """Shared provenance envelope v1.0 preserving all tool-specific payload fields."""

    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"
    available: bool
    tier: Literal[1, 2, 3] | None = None
    vocabulary: VocabularyId | None = None
    reason: str | None = None
    detail: str | None = None
    time: Instant | None = None
    basis: str | None = None
    source: str | list[str] | None = None
    series: str | list[str] | dict[str, Any] | None = None
    caveats: list[Caveat] = Field(default_factory=list)
    not_answered: list[UnansweredItem] = Field(default_factory=list)
    unknowns: list[str] | None = None

    @model_validator(mode="after")
    def _require_reason_when_unavailable(self) -> Self:
        if not self.available and (self.reason is None or not self.reason.strip()):
            raise ValueError("reason must be a non-empty string when available is False")
        return self


def check_envelope(result: dict[str, Any]) -> ProvenanceEnvelope:
    """Validate `result` against `ProvenanceEnvelope` and return the parsed model."""
    return ProvenanceEnvelope.model_validate(result)
