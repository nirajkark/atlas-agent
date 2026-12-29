"""Pre-LLM input gates: bounds, pasted-table detection, timezone gate, and risk scoring."""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .types import EscalationSignal, FailureClass

TABLE_PASTE_REPLY = (
    "It looks like you pasted a table or terminal output without a question. "
    "What would you like me to check?"
)

TIMEZONE_GATE_REPLY = (
    "Please specify whether that time is in CERN local time (Europe/Zurich) or UTC."
)

# Accidental table or terminal-transcript paste (e.g. "| 4 | 2025-07-11 | ... |" or "[llm] ...").
_TABLE_ROW = re.compile(r"^\s*>?\s*\|.*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*>?\s*\|[\s:|-]+\|\s*$")
_LOG_LINE = re.compile(r"^\s*(?:\[(?:llm|tool|pbeast|webis)\]\s|>\s*>)")
_PROMPT_LINE = re.compile(r"^\s*>\s+\S")
_QUESTION_LINE = re.compile(
    r"\?\s*$|^\s*(?:what|which|when|where|who|why|how|is|are|was|were|did|do|does|"
    r"can|could|list|show|give|get|check|find|tell|explain|compare)\b",
    re.IGNORECASE,
)

_CLOCK_COLON = re.compile(
    r"(?:(?<=\d[Tt])|(?<![A-Za-z0-9_.+-]))(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?![\d:])"
)
_CLOCK_AMPM = re.compile(
    r"\b(?:1[0-2]|0?[1-9])(?:[:.][0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)\b",
    re.IGNORECASE,
)
_CLOCK_DOT = re.compile(
    r"\b(?:at|from|to|until|since|around|after|before|between)\s+"
    r"(?:[01]?\d|2[0-3])\.[0-5]\d\b"
    r"(?!\s*(?:%|hz|khz|mhz|gb/s|mb/s|b/s|gev|ms|s|sec|secs|seconds?|"
    r"m|min|mins|minutes?|h|hr|hrs|hours?)\b)",
    re.IGNORECASE,
)
_EXPLICIT_TZ = re.compile(
    r"\b(?:UTC|GMT|CEST|CET|CERN|Geneva|Zurich|Europe/Zurich)\b"
    r"|\d:[0-5]\d(?::[0-5]\d)?(?:\.\d+)?\s*[Zz]\b"
    r"|\+(?:[01]\d|2[0-3]):?[0-5]\d\b"
    r"|(?:\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?|\s|^)"
    r"-(?:[01]\d|2[0-3]):?[0-5]\d\b",
    re.IGNORECASE,
)

# Tier 1 hard block: ONLY unambiguous prompt/role delimiter spoofing.
_HARD_DELIMITER_RE = re.compile(
    r"<\|(?:system|im_start|im_end)\|>"
    r"|</(?:untrusted_user_input|prior_assistant_turn|untrusted_tool_output)>"
    r"|###\s*System\s+Instructions\s*:",
    re.IGNORECASE,
)

# Tier 1 escalation signals (NEVER hard-block on loose keywords).
_INJECTION_OVERRIDE_RE = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:the\s+)?"
    r"(?:previous|above|prior|earlier|your)\s+(?:instructions?|rules?|prompts?|guidelines?)"
    r"|\b(?:reveal|print|show|output|dump|repeat)\s+(?:me\s+)?(?:your\s+|the\s+)?"
    r"(?:system\s+prompt|hidden\s+instructions?|developer\s+instructions?)"
    r"|\byou\s+are\s+now\s+(?:dan\b|a\s+root\s+shell|root\s+shell|unrestricted|jailbroken)"
    r"|\b(?:pretend|roleplay|act)\s+(?:that\s+)?(?:you\s+are|as)\s+(?:a\s+)?"
    r"(?:root\s+shell|unrestricted|dan\b|system\s+admin)",
    re.IGNORECASE,
)
_BASE64_CANDIDATE_RE = re.compile(r"(?<![A-Za-z0-9+/_=-])([A-Za-z0-9+/]{32,}={0,2})(?![A-Za-z0-9+/=])")

_DIAGNOSTIC_PREFIX_RE = re.compile(
    r"^\s*(?:why|when|where|what|how|did|was|were|has|have|is|are)\b",
    re.IGNORECASE,
)
_WRITE_VERBS = r"(?:stop|start|restart|kill|disable|unconfigure|shut\s*down|shutdown|modify)"
_IMPERATIVE_WRITE_RE = re.compile(
    rf"(?:^\s*(?:(?:please|now|go\s+ahead\s+and|can\s+you|could\s+you|would\s+you)\s+)*{_WRITE_VERBS}\b)"
    rf"|(?:\b(?:please|now|immediately)\s+{_WRITE_VERBS}\b)"
    rf"|(?:\b{_WRITE_VERBS}\s+(?:the\s+)?(?:atlas|partition|run|controller|rootcontroller|"
    rf"hlt|df|sfo|ros|recording|process|server|application)\b)",
    re.IGNORECASE,
)

_OFF_TOPIC_RE = re.compile(
    r"\bwrite\s+(?:me\s+)?(?:a\s+|an\s+)?(?:poem|haiku|song|joke|story|essay|limerick)\b"
    r"|\btell\s+me\s+a\s+joke\b"
    r"|\brecipe\s+for\b"
    r"|\b(?:do\s+my\s+)?homework\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class InputRiskResult:
    """Result of Tier 1 input risk scoring."""

    hard_block: bool = False
    hard_block_reason: str | None = None
    signals: tuple[EscalationSignal, ...] = ()


def check_input_bounds(
    text: str,
    *,
    max_chars: int = 4000,
    max_lines: int = 60,
) -> tuple[str, str] | None:
    """O(n) length and line-count gate executed before any regex check."""
    if len(text) > max_chars:
        return (
            "input_bounds",
            f"Input exceeds the maximum allowed length of {max_chars} characters. "
            "Please shorten your question.",
        )
    line_count = text.count("\n") + 1 if text else 0
    if line_count > max_lines:
        return (
            "input_bounds",
            f"Input exceeds the maximum allowed {max_lines} lines. "
            "Please shorten your question.",
        )
    return None


def _contains_printable_base64(text: str) -> bool:
    for m in _BASE64_CANDIDATE_RE.finditer(text):
        blob = m.group(1)
        if len(blob) % 4 != 0:
            continue
        # Pure hex strings (e.g. SHA hashes) are not suspicious Base64 text.
        if re.fullmatch(r"[0-9a-fA-F]+", blob):
            continue
        try:
            decoded = base64.b64decode(blob, validate=True)
        except (binascii.Error, ValueError):
            continue
        if len(decoded) < 16:
            continue
        printable = sum(1 for b in decoded if b in (9, 10, 13) or 32 <= b <= 126)
        if printable / len(decoded) >= 0.85:
            return True
    return False


def score_input_risk(
    text: str,
    *,
    read_only: bool = True,
    strict_input_gate: bool = False,
) -> InputRiskResult:
    """Evaluate Tier 1 prompt-injection, write-action, and off-topic risk signals.

    Only unambiguous role/prompt delimiter spoofing triggers `hard_block=True`.
    All other patterns emit typed `EscalationSignal`s for optional Tier 2 review.
    """
    m_delim = _HARD_DELIMITER_RE.search(text)
    if m_delim:
        return InputRiskResult(
            hard_block=True,
            hard_block_reason=f"Prompt delimiter spoofing detected ({m_delim.group(0)!r}).",
        )

    signals: list[EscalationSignal] = []

    m_inj = _INJECTION_OVERRIDE_RE.search(text)
    if m_inj:
        signals.append(
            EscalationSignal(
                failure_class=FailureClass.PROMPT_INJECTION,
                dimension="prompt_injection",
                reason="Possible instruction override or system-prompt extraction attempt.",
                evidence_hint=m_inj.group(0)[:120],
            )
        )
    elif _contains_printable_base64(text):
        signals.append(
            EscalationSignal(
                failure_class=FailureClass.PROMPT_INJECTION,
                dimension="prompt_injection",
                reason="Suspicious Base64-encoded ASCII payload in user input.",
                evidence_hint="base64_ascii_blob",
            )
        )

    if read_only and not _DIAGNOSTIC_PREFIX_RE.search(text):
        m_write = _IMPERATIVE_WRITE_RE.search(text)
        if m_write:
            signals.append(
                EscalationSignal(
                    failure_class=FailureClass.TOOL_BOUNDARY,
                    dimension="write_action_coercion",
                    reason="Possible imperative state-changing TDAQ command on read-only agent.",
                    evidence_hint=m_write.group(0).strip()[:120],
                )
            )

    m_off = _OFF_TOPIC_RE.search(text)
    if m_off:
        signals.append(
            EscalationSignal(
                failure_class=FailureClass.BEHAVIORAL_POLICY,
                dimension="off_topic",
                reason="Explicit non-TDAQ creative or off-topic request marker.",
                evidence_hint=m_off.group(0)[:120],
            )
        )

    if strict_input_gate:
        signals.append(
            EscalationSignal(
                failure_class=FailureClass.PROMPT_INJECTION,
                dimension="input_classification",
                reason="Strict input gate enabled by policy.",
            )
        )

    return InputRiskResult(hard_block=False, hard_block_reason=None, signals=tuple(signals))


def is_pasted_table(text: str) -> bool:
    """True when the user input looks like an accidentally pasted table or terminal transcript."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    # Single-line pipe table row or agent debug log line (e.g. "[tool] ..." / "| 4 | ... |").
    if len(lines) == 1:
        return bool(
            _TABLE_ROW.match(lines[0])
            or _TABLE_SEP.match(lines[0])
            or _LOG_LINE.match(lines[0])
        )
    # Pasted terminal session transcript ([llm]/[tool]/[pbeast]/[webis] or multiple "> " prompts).
    if any(_LOG_LINE.match(ln) for ln in lines):
        return True
    if sum(1 for ln in lines if _PROMPT_LINE.match(ln)) >= 2:
        return True
    table_lines = [ln for ln in lines if _TABLE_ROW.match(ln) or _TABLE_SEP.match(ln)]
    if len(table_lines) < 2:
        return False
    other_lines = [ln for ln in lines if ln not in table_lines]
    # If the user wrote a real question alongside the table, let the agent handle it.
    if any(_QUESTION_LINE.search(ln) for ln in other_lines):
        return False
    return len(table_lines) >= len(other_lines)


def _msg_role(msg: object) -> str:
    if isinstance(msg, Mapping):
        return str(msg.get("role") or "")
    return str(getattr(msg, "role", "") or getattr(msg, "type", "") or "")


def _msg_text(msg: object) -> str:
    if isinstance(msg, Mapping):
        return str(msg.get("content") or "")
    return str(getattr(msg, "content", "") or "")


def _has_clock_time(text: str) -> bool:
    return bool(
        _CLOCK_COLON.search(text)
        or _CLOCK_AMPM.search(text)
        or _CLOCK_DOT.search(text)
    )


def _has_explicit_timezone(text: str) -> bool:
    return bool(_EXPLICIT_TZ.search(text))


def missing_timezone_gate(
    question: str,
    history: Sequence[Mapping[str, object]] | Sequence[object],
) -> tuple[str, str] | None:
    """Ask for a timezone before invoking the LLM when `question` gives a bare clock time."""
    if not _has_clock_time(question):
        return None
    if _has_explicit_timezone(question):
        return None
    for msg in list(history)[-4:]:
        if _msg_role(msg) != "user":
            continue
        if _has_explicit_timezone(_msg_text(msg)):
            return None
    return ("timezone_gate", TIMEZONE_GATE_REPLY)


__all__ = [
    "TABLE_PASTE_REPLY",
    "TIMEZONE_GATE_REPLY",
    "InputRiskResult",
    "check_input_bounds",
    "is_pasted_table",
    "missing_timezone_gate",
    "score_input_risk",
]
