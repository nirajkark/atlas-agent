"""The shared provenance fields of a tool result, as a typed model.

Both servers use the same field names, so checks can read fields instead of guessing from text:
- available: false means no value (reason and detail say why); never "not running";
- time: the instant asked about or reported, in both zones (tdaq.describe);
- basis: how the value was decided ("same value archived before and after", ...);
- source: where it came from (Webis URL, P-BEAST endpoint or series id);
- unknowns: what could not be decided.
"""

from pydantic import BaseModel, ConfigDict


class Instant(BaseModel):
    cern_local: str
    utc: str


class Provenance(BaseModel):
    model_config = ConfigDict(extra="allow")     # tool-specific fields stay as they are

    available: bool
    reason: str | None = None
    detail: str | None = None
    time: Instant | None = None
    basis: str | None = None
    source: str | list[str] | None = None
    series: str | list[str] | dict | None = None
    unknowns: list[str] | None = None


def check(result: dict) -> Provenance:
    """Validate the shared fields of a tool result (raises pydantic.ValidationError)."""
    return Provenance.model_validate(result)
