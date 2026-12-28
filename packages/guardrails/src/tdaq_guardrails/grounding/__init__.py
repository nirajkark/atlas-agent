"""Typed Grounding v2: every number, exact ID, date, clock time, state, and boolean
claim in an answer must be supported by structured facts extracted from tool results
(or from the user's question for numbers/dates/times).

Replaces flat regex scraping of dumped JSON with structured JSON traversal:
- Strips non-telemetry prose/meta keys (`detail`, `header`, `summary`, `*_note`, etc.)
  so error/explanatory text cannot validate fabricated values.
- Protects exact identifiers (`run_number`, `lumiblock`, `pid`, etc.) in `exact_ids`
  so unit scaling (`SCALES`) and rounding tolerances never apply to them.
- Bounds integer rounding tolerance to at most 1% relative error (fixes "1000 Hz"
  slipping past 1400 via trailing-zero explosion).
- Verifies explicit RC FSM state assertions and boolean flags (`fault`, `busy`,
  `recording_enabled`, `running`, `ready4physics`) without false-positiving on negations.
- Supports optional `prior_tool_results` for immutable archive follow-up turns.
"""

from .checker import ungrounded
from .extract import GroundingSources, sources_of
from .states import KNOWN_STATES

__all__ = [
    "KNOWN_STATES",
    "GroundingSources",
    "sources_of",
    "ungrounded",
]
