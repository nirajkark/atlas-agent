"""Isolated Tier 2 LLM judge adapter subpackage (`tdaq_guardrails.llm`).

Not imported by `tdaq_guardrails.__init__`; requires the optional `tdaq-guardrails[llm]` extra.
`client` symbols are lazily loaded on attribute access so importing `schemas` or `rubrics`
leaves `openai` completely unimported.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .rubrics import build_pre_input_messages, escape_xml_text
from .schemas import PreInputJudgeSchema, extract_json_object, strict_json_schema

if TYPE_CHECKING:
    from .client import DEFAULT_JUDGE_BASE_URL, JudgeClientConfig, OpenAiLlmJudge

_CLIENT_EXPORTS = frozenset({"DEFAULT_JUDGE_BASE_URL", "JudgeClientConfig", "OpenAiLlmJudge"})


def __getattr__(name: str) -> Any:
    if name in _CLIENT_EXPORTS:
        from . import client

        return getattr(client, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DEFAULT_JUDGE_BASE_URL",
    "JudgeClientConfig",
    "OpenAiLlmJudge",
    "PreInputJudgeSchema",
    "build_pre_input_messages",
    "escape_xml_text",
    "extract_json_object",
    "strict_json_schema",
]
