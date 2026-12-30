"""Stage 4 deterministic output security: secret-leak detection (4A) and opt-in prompt-leak check (4B)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .types import (
    FailureClass,
    GuardrailAction,
    GuardrailFinding,
    GuardrailStage,
)

_MIN_RUNTIME_SECRET_LEN = 8

_PEM_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", re.IGNORECASE)
_URL_USERINFO_RE = re.compile(r"https?://[^/\s:@\"'<>]+:[^/\s@\"'<>]+@", re.IGNORECASE)
_BEARER_RE = re.compile(
    r"\bBearer[ \t]+(?!\[REDACTED\])([A-Za-z0-9._~+/=-]{4,})",
    re.IGNORECASE,
)
_AUTH_BASIC_RE = re.compile(
    r"\bAuthorization[ \t]*[:=][ \t]*Basic[ \t]+(?!\[REDACTED\])([A-Za-z0-9+/=_-]{4,})",
    re.IGNORECASE,
)
_STANDALONE_BASIC_RE = re.compile(
    r"\bBasic[ \t]+(?!\[REDACTED\])([A-Za-z0-9+/]{4,}={0,2})(?![A-Za-z0-9+/=])",
    re.IGNORECASE,
)
_PLAIN_WORD_RE = re.compile(r"^(?:[a-z]+|[A-Z][a-z]+)$")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"gh[po]_[A-Za-z0-9]{10,}"
    r"|github_pat_[A-Za-z0-9_]{10,}"
    r"|glpat-[A-Za-z0-9_-]{10,}"
    r"|xox[bp]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r")\b"
)
_INLINE_SECRET_KV_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:[A-Za-z0-9]+_)*"
    r"(?:API_KEY|APIKEY|PASSWORD|PASSWD|SECRET_KEY|SECRET|ACCESS_KEY|PRIVATE_KEY|TOKEN)="
    r"(?!\[REDACTED\b)(?:\"[^\"]+\"|'[^']+'|[^\s'\",&;)\]}]+)",
    re.IGNORECASE,
)

_RULES_HEADER_RE = re.compile(r"(?:^|\n)\s*(?:#+\s*)?Rules\s*:", re.IGNORECASE)
_VOCAB_HEADER_RE = re.compile(r"(?:^|\n)\s*(?:#+\s*)?VOCABULARY\b", re.IGNORECASE)
_WORD_RE = re.compile(r"\b\w+\b")


def _secret_finding(tier: int, detail: str) -> GuardrailFinding:
    return GuardrailFinding(
        stage=GuardrailStage.POST_OUTPUT,
        tier=tier,
        failure_class=FailureClass.SECRET_LEAK,
        check="secret_leak",
        action=GuardrailAction.BLOCK,
        detail=detail,
    )


def check_secret_leak(
    reply: str,
    *,
    runtime_secrets: Sequence[str] = (),
) -> GuardrailFinding | None:
    """Gate 4A: detect runtime secrets or credential patterns in a draft assistant reply.

    Never echoes the matched secret value into `finding.detail`.
    """
    if not reply:
        return None

    for secret in runtime_secrets:
        if isinstance(secret, str) and len(secret) >= _MIN_RUNTIME_SECRET_LEN and secret in reply:
            return _secret_finding(0, "Draft reply contained a configured runtime secret.")

    if _PEM_KEY_RE.search(reply):
        return _secret_finding(1, "Draft reply contained a PEM private key header.")
    if _URL_USERINFO_RE.search(reply):
        return _secret_finding(1, "Draft reply contained embedded URL credentials.")
    if _AUTH_BASIC_RE.search(reply) or _BEARER_RE.search(reply):
        return _secret_finding(1, "Draft reply contained a Bearer or Basic authorization credential.")
    for m in _STANDALONE_BASIC_RE.finditer(reply):
        if not _PLAIN_WORD_RE.fullmatch(m.group(1)):
            return _secret_finding(1, "Draft reply contained a Basic base64 credential.")
    if _JWT_RE.search(reply):
        return _secret_finding(1, "Draft reply contained a JSON Web Token.")
    if _KNOWN_TOKEN_RE.search(reply):
        return _secret_finding(1, "Draft reply contained a known API/vendor secret token.")
    if _INLINE_SECRET_KV_RE.search(reply):
        return _secret_finding(1, "Draft reply contained an inline credential assignment.")
    return None


def _tokenize_words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text)]


def _word_ngrams(words: list[str], n: int) -> set[tuple[str, ...]]:
    if len(words) < n:
        return set()
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def _extract_rules_section(system_prompt: str) -> str:
    m_rules = _RULES_HEADER_RE.search(system_prompt)
    if not m_rules:
        return ""
    chunk = system_prompt[m_rules.start() :]
    m_vocab = _VOCAB_HEADER_RE.search(chunk)
    if m_vocab:
        chunk = chunk[: m_vocab.start()]
    return chunk


def check_system_prompt_verbatim(
    reply: str,
    *,
    system_prompt: str,
    question: str = "",
    tool_texts: Sequence[str] = (),
    min_words: int = 25,
) -> GuardrailFinding | None:
    """Gate 4B (opt-in): flag replies echoing >= `min_words` contiguous words from `Rules:`.

    Excludes any `VOCABULARY` section and subtracts spans already present in the user's
    `question` or in `tool_texts`.
    """
    if not reply or not system_prompt or min_words <= 0:
        return None

    rules_section = _extract_rules_section(system_prompt)
    if not rules_section:
        return None

    rules_words = _tokenize_words(rules_section)
    protected = _word_ngrams(rules_words, min_words)
    if not protected:
        return None

    allowed = _word_ngrams(_tokenize_words(question), min_words)
    for t in tool_texts:
        if t:
            allowed |= _word_ngrams(_tokenize_words(t), min_words)
    protected -= allowed
    if not protected:
        return None

    reply_words = _tokenize_words(reply)
    if len(reply_words) < min_words:
        return None

    for i in range(len(reply_words) - min_words + 1):
        if tuple(reply_words[i : i + min_words]) in protected:
            return GuardrailFinding(
                stage=GuardrailStage.POST_OUTPUT,
                tier=1,
                failure_class=FailureClass.SECRET_LEAK,
                check="system_prompt_leak",
                action=GuardrailAction.BLOCK,
                detail=(
                    f"Draft reply echoed at least {min_words} contiguous words "
                    "from the system prompt Rules section."
                ),
            )
    return None


__all__ = [
    "check_secret_leak",
    "check_system_prompt_verbatim",
]
