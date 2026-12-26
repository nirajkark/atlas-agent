"""Telemetry-claim detection and live-snapshot history stamping."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from tdaq_runtime.core.formatting import describe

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
_STATE_TARGET = (
    rf"(?:{_MD}(?:{_RC_STATES})\b"
    rf"|in\s+(?:the\s+)?{_MD}(?:{_RC_STATES})\b"
    rf"|in\s+(?:{_MD}(?:a|an)\b{_MD}\s+)?{_MD}(?:fault|error)\b{_MD}(?:\s+state\b)?)"
)
_TELEMETRY_CLAIM = re.compile(
    rf"{_STATE_VERB}{_OPT_MOD}\s+{_STATE_TARGET}"
    r"|\b(?:fault|busy)\s*=\s*(?:true|false)\b"
    r"|\b(?:no|has)\s+faults?\b"
    rf"|\brun\s*(?:number|#)\s*{_MD}\d+\b"
    rf"|\blumiblock\s*{_MD}#?\s*\d+\b"
    r"|\b\d[\d,]*\s+events\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s*(?:hz|khz|mhz|gb/s|mb/s|b/s|gev)\b",
    re.IGNORECASE,
)


def has_telemetry_claim(text: str) -> bool:
    """Return True when `text` asserts TDAQ telemetry that must be backed by a tool call."""
    return bool(_TELEMETRY_CLAIM.search(text))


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
