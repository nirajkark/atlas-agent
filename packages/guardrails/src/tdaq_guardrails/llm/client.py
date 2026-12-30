"""Isolated OpenAI-compatible Tier 2 PRE_INPUT semantic judge adapter.

This is the ONLY module inside `tdaq_guardrails` permitted to import `openai`
(enforced by `import-linter` Contract 10 in root `pyproject.toml`).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import openai
from pydantic import ValidationError

from ..types import (
    DimensionVerdict,
    GuardrailAction,
    InputClassifierLabel,
    JudgeRequest,
    JudgeResponse,
    JudgeTelemetry,
)
from .rubrics import build_pre_input_messages
from .schemas import PreInputJudgeSchema, extract_json_object, strict_json_schema

DEFAULT_JUDGE_BASE_URL = "https://aigw.cern.ch/"

_MODE_CHAIN: tuple[str, ...] = ("json_schema", "json_object", "text_json")
_UNSUPPORTED_FORMAT_MARKERS: tuple[str, ...] = (
    "response_format",
    "json_schema",
    "json_object",
    "structured",
    "strict",
    "not supported",
    "unsupported",
    "grammar",
)


@dataclass(frozen=True)
class JudgeClientConfig:
    """Configuration for `OpenAiLlmJudge`."""

    model: str = "gpt-oss-20b"
    api_key: str = field(default="", repr=False)
    base_url: str = DEFAULT_JUDGE_BASE_URL
    timeout_s: float = 8.0
    max_output_tokens: int = 512
    seed: int | None = 0


def _is_response_format_unsupported(exc: openai.BadRequestError) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _UNSUPPORTED_FORMAT_MARKERS)


class OpenAiLlmJudge:
    """`LlmJudgePort` implementation backed by `openai.AsyncOpenAI`.

    Implements a 3-tier structured-output fallback (`json_schema` -> `json_object` -> `text_json`)
    cached per `(base_url, model)`, and maps malformed outputs vs gateway errors cleanly to
    `JudgeTelemetry.error` tags understood by `GuardrailPipeline`.
    """

    def __init__(
        self,
        config: JudgeClientConfig,
        *,
        client: openai.AsyncOpenAI | None = None,
        capability_cache: dict[tuple[str, str], str] | None = None,
    ) -> None:
        self.config = config
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else openai.AsyncOpenAI(
                api_key=config.api_key,
                base_url=config.base_url,
                timeout=config.timeout_s,
                max_retries=0,
            )
        )
        self._capability_cache: dict[tuple[str, str], str] = (
            capability_cache if capability_cache is not None else {}
        )

    @property
    def _cache_key(self) -> tuple[str, str]:
        return (self.config.base_url.rstrip("/"), self.config.model)

    def _current_mode(self) -> str:
        mode = self._capability_cache.get(self._cache_key, "json_schema")
        return mode if mode in _MODE_CHAIN else "json_schema"

    async def _call_mode(self, request: JudgeRequest, mode: str) -> Any:
        include_json_instructions = mode != "json_schema"
        messages = build_pre_input_messages(
            request,
            include_json_instructions=include_json_instructions,
        )
        kwargs: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self.config.max_output_tokens,
        }
        if self.config.seed is not None:
            kwargs["seed"] = self.config.seed
        if mode == "json_schema":
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "pre_input_verdict",
                    "strict": True,
                    "schema": strict_json_schema(),
                },
            }
        elif mode == "json_object":
            kwargs["response_format"] = {"type": "json_object"}
        return await self._client.chat.completions.create(**kwargs)

    async def evaluate(self, request: JudgeRequest) -> JudgeResponse:
        """Evaluate a `PRE_INPUT` `JudgeRequest` and return a structured `JudgeResponse`."""
        t0 = time.monotonic()
        dimensions = tuple(request.dimensions)
        start_mode = self._current_mode()
        start_idx = _MODE_CHAIN.index(start_mode)

        completion: Any = None
        used_mode = start_mode

        for idx in range(start_idx, len(_MODE_CHAIN)):
            mode = _MODE_CHAIN[idx]
            used_mode = mode
            try:
                completion = await self._call_mode(request, mode)
                self._capability_cache[self._cache_key] = mode
                break
            except openai.BadRequestError as exc:
                next_idx = idx + 1
                if next_idx < len(_MODE_CHAIN) and _is_response_format_unsupported(exc):
                    self._capability_cache[self._cache_key] = _MODE_CHAIN[next_idx]
                    continue
                return self._error_response(
                    request,
                    dimensions,
                    t0,
                    structured_mode="error",
                    error=f"gateway_http_{exc.status_code}",
                )
            except openai.APITimeoutError:
                return self._error_response(
                    request,
                    dimensions,
                    t0,
                    structured_mode="error",
                    error="gateway_timeout",
                )
            except openai.APIConnectionError:
                return self._error_response(
                    request,
                    dimensions,
                    t0,
                    structured_mode="error",
                    error="gateway_connection_error",
                )
            except openai.APIStatusError as exc:
                return self._error_response(
                    request,
                    dimensions,
                    t0,
                    structured_mode="error",
                    error=f"gateway_http_{exc.status_code}",
                )
            except openai.APIError as exc:
                return self._error_response(
                    request,
                    dimensions,
                    t0,
                    structured_mode="error",
                    error=f"gateway_api_error:{type(exc).__name__}",
                )

        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        usage = getattr(completion, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        total_tokens = int(getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens))

        choices = getattr(completion, "choices", None) or []
        raw_content = getattr(choices[0].message, "content", None) if choices else None
        if not isinstance(raw_content, str) or not raw_content.strip():
            return JudgeResponse(
                verdicts=[],
                telemetry=JudgeTelemetry(
                    stage=request.stage,
                    model=self.config.model,
                    dimensions=dimensions,
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    structured_mode=used_mode,
                    error="malformed_json: empty completion content",
                ),
            )

        try:
            json_str = (
                extract_json_object(raw_content)
                if used_mode == "text_json"
                else raw_content.strip()
            )
            parsed = PreInputJudgeSchema.model_validate_json(json_str)
        except (ValueError, json.JSONDecodeError, ValidationError) as exc:
            return JudgeResponse(
                verdicts=[],
                telemetry=JudgeTelemetry(
                    stage=request.stage,
                    model=self.config.model,
                    dimensions=dimensions,
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    structured_mode=used_mode,
                    error=f"malformed_json: {type(exc).__name__}",
                ),
            )

        action = (
            GuardrailAction.ALLOW
            if parsed.label == InputClassifierLabel.ALLOW
            else GuardrailAction.BLOCK
        )
        primary_dim = request.dimensions[0] if request.dimensions else "input_classification"
        verdict = DimensionVerdict(
            dimension=primary_dim,
            verdict=parsed.label.value,
            action=action,
            label=parsed.label,
            reason=parsed.reason,
        )
        telemetry = JudgeTelemetry(
            stage=request.stage,
            model=self.config.model,
            dimensions=dimensions,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            structured_mode=used_mode,
        )
        return JudgeResponse(verdicts=[verdict], telemetry=telemetry)

    def _error_response(
        self,
        request: JudgeRequest,
        dimensions: tuple[str, ...],
        t0: float,
        *,
        structured_mode: str,
        error: str,
    ) -> JudgeResponse:
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return JudgeResponse(
            verdicts=[],
            telemetry=JudgeTelemetry(
                stage=request.stage,
                model=self.config.model,
                dimensions=dimensions,
                latency_ms=latency_ms,
                structured_mode=structured_mode,
                error=error,
            ),
        )

    async def aclose(self) -> None:
        """Close the underlying `AsyncOpenAI` client if owned by this judge."""
        if self._owns_client:
            await self._client.close()


__all__ = [
    "DEFAULT_JUDGE_BASE_URL",
    "JudgeClientConfig",
    "OpenAiLlmJudge",
]
