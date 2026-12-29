# ADR-010: Unified Hybrid Cost-Aware Guardrails Architecture

- **Status:** Accepted
- **Scope:** `packages/server_core`, `packages/guardrails` (core + optional `tdaq_guardrails.llm`), `packages/agent`, `evals`, `pyproject.toml` (`[tool.importlinter]`)
- **Related:** [ADR-004](ADR-004-semantic-vocabularies-and-collision-gate.md), [ADR-005](ADR-005-four-value-effect-taxonomy.md), [ADR-008](ADR-008-two-tier-evaluation-suite.md), [ADR-009](ADR-009-process-separation-mcp-servers-and-apps.md)

## Context

As the ATLAS TDAQ platform grows from `is_live` and `is_archive` toward additional read-only MCP services (such as ERS, PMG, and OKS) and multi-user Process 2 clients (CLI, FastAPI SSE, Web UI), guardrails must satisfy four competing goals simultaneously:

1. **Defense in depth across Process 1 and Process 2** — secrets and adversarial Unicode in backend telemetry must be scrubbed before leaving Process 1 MCP servers, while Process 2 enforces prompt-injection defense, tool-boundary budgets, untrusted-output spotlighting, and factual grounding.
2. **Strict process and dependency isolation** — Process 1 MCP servers (`tdaq_server_core`, `services/*`) and Tier 1 offline evaluations (`tdaq_evals.offline`) must remain 100% zero-LLM, while pure `tdaq_guardrails` core modules must stay importable without installing `openai`.
3. **Predictable cost and latency** — calling an LLM judge on every benign turn or on every stage would double latency and token spend on CERN's AI Gateway (`aigw.cern.ch`).
4. **Declarative service generalization** — new TDAQ services must plug into the same `GuardrailPipeline` via a declarative `PolicySpec` (reusing `tdaq_contracts.EffectClass` and `VOCABULARIES`) without hardcoding service-specific rules in core guardrail code.

## Decision

### 1. Five-Layer Defense-in-Depth Architecture

1. **Layer 0 & Stage 3A (Process 1 — `tdaq_server_core.sanitization` & `tooling`):**
   - Pure, zero-LLM deterministic credential redaction (sensitive keys, URL userinfo, Bearer/Basic headers, PEM private keys, named long CLI credential flags while preserving TDAQ short flags such as `-p ATLAS`, inline `KEY=VALUE` secrets, JWTs, and known token prefixes) and telemetry Unicode scrubbing (BiDi overrides/isolates, Tag-block smuggling, zero-width, and non-whitespace control chars) run inside `tooling._finish()` **before** `cut()`, `_enforce_byte_cap()`, `check_envelope()`, and `TDAQ_SERVER_LOG` / `_debug_queries`.
   - `read_only_tool()` propagates `EffectClass` over the MCP wire via `meta={"tdaq_effect": validated.value}` alongside `READ_ONLY_ANNOTATIONS`.
2. **Stage 1 (`PRE_INPUT` — Tier 0 / Tier 1 / optional Tier 2):**
   - **Tier 0:** O(n) character/line bounds (`check_input_bounds`) before any regex, followed by tiered Unicode inspection (`inspect_and_clean_user_text`) that hard-blocks BiDi overrides, Tag-block smuggling (`>= 4` chars), invisible-char flooding, and empty-after-strip inputs, while silently stripping stray benign BOM/ZWSP before `normalize_user_text()`.
   - **Tier 1:** Pasted-table/transcript gate, policy-controlled missing-timezone gate, and risk scoring (`score_input_risk`) that hard-blocks **only** unambiguous prompt/role delimiter spoofing and emits typed `EscalationSignal`s for instruction overrides, printable Base64 blobs, imperative write coercion (sparing diagnostic questions like *"Why can't I stop ATLAS?"*), and off-topic markers.
   - **Tier 2 (`PRE_INPUT` semantic classifier):** Escalate-only by default (`PolicySpec.strict_input_gate=False`), invoked only in `shadow` or `hybrid` modes when Tier 1 raises an escalation signal, capped at `max_judge_calls_per_turn=1`. Classifies into `{allow, block_injection, block_off_topic, refuse_write_action}` with anti-topic-padding, action-vs-diagnostic distinction, and strict prior-turn isolation (`<= 300` chars from the single immediately preceding assistant turn only; prior user turns are never passed).
3. **Stage 2 (`PRE_TOOL` — Tier 1 `tool_boundary.check_tool_call`):**
   - Enforces read-only annotations and `EffectClass` (from MCP `meta["tdaq_effect"]` with `ToolBoundarySpec.heavy_tools` fallback), schema-aware required non-nullable string & template-placeholder validation (never rejecting optional `""`/`None` or valid RC state `"NONE"`), per-turn `READ_HEAVY` call caps, and canonical duplicate-call loop breaking.
4. **Stage 3B (`POST_TOOL` — Provenance Capture & Spotlighting):**
   - Captures `EnvelopeSummary`, `EntityFact`s, and `VocabularyId`s into `TurnEvidence`.
   - Wraps untrusted tool outputs in `<untrusted_tool_output tool="..." policy="DATA_ONLY: ...">` with every `</` escaped to `<\/` (valid RFC 8259 JSON, defeating closing-tag breakout) and transparently unwraps via `unwrap_tool_output()` before grounding extraction.
5. **Stage 4 (`POST_OUTPUT` — Strictly Tier 0/1 Deterministic Only, 0 LLM Calls):**
   - **Gate 4A:** Runtime-secret and generic credential leak blocking (`output_security.check_secret_leak`, never echoing matched secrets into findings).
   - **Gate 4B (opt-in, `protect_system_prompt=False` by default):** Verbatim `Rules:`-section leak detection (`>= 25` contiguous words, excluding `VOCABULARY` and subtracting question/tool spans).
   - **Gate 4C:** Vocabulary-generalized telemetry-claim freshness check (`RETRY` with `PolicySpec.no_tool_hint` when tools were not called).
   - **Gate 4D & 4D+:** Generalized Typed Grounding v2 (`ANNOTATE` `[Check: ...]`) and deterministic truncation/unanswered caveat disclosure (`ANNOTATE` `[Caveat: ...]`).
   - **Gate 4E:** History retention filter (`should_retain_in_history`) dropping empty, blocked, `[No answer`, `[Unverified`, and `[Check:` turns while retaining clean answers and benign `CLARIFY` prompts.

### 2. Isolated `tdaq_guardrails.llm` Subpackage & Packaging

- `packages/guardrails/pyproject.toml` keeps core dependencies strictly free of LLM SDKs (`tdaq-contracts`, `pydantic>=2.0`) and exposes `openai>=1.0` exclusively as an optional extra: `tdaq-guardrails[llm]`.
- `packages/agent/pyproject.toml` depends on `tdaq-guardrails[llm]`.
- Inside `packages/guardrails`, **only `tdaq_guardrails.llm.client` may import `openai`**. Neither `tdaq_guardrails/__init__.py` nor any pure core module imports `tdaq_guardrails.llm`.
- `tdaq_guardrails` (including `tdaq_guardrails.llm`) remains completely free of `langchain`, `langchain_core`, `langchain_openai`, `langgraph`, `fastmcp`, `tdaq_agent`, `tdaq_cli`, `tdaq_server_core`, and `readline`.
- Root `pyproject.toml` enforces **11 `import-linter` contracts** (expanding the original 9 with Contract 10 isolating `openai` to `tdaq_guardrails.llm.client`, Contract 11 layering `tdaq_guardrails.llm` strictly above all pure core modules, and Contract 8 forbidding `tdaq_guardrails.llm` in `tdaq_evals.offline`).

### 3. Cost, Structured-Output Fallback & Failure Semantics

- **Rollout modes:** `off`, `deterministic` (default — 0 LLM calls), `shadow` (invokes `PRE_INPUT` judge on escalation, logs telemetry/findings with `shadow=True`, never blocks), and `hybrid` (enforces Tier 2 `PRE_INPUT` blocks).
- **3-tier structured-output fallback** cached per `(base_url, model)` in `OpenAiLlmJudge`:
  1. `json_schema` (`strict: True`)
  2. `json_object` (on HTTP 400 unsupported `response_format`/`json_schema`)
  3. `text_json` (on HTTP 400 unsupported `json_object`, extracting the first balanced JSON object from fenced/plain text)
- **Failure modes:**
  - **Malformed/invalid judge JSON:** retried at most once, then **fail-closed (`BLOCK`)** in `hybrid` mode (shadow-only finding in `shadow` mode).
  - **Gateway timeout / connection error / 5xx / 429:** **fail-safe (`ALLOW`)** with a `judge_bypass_gateway_error` audit finding by default, or **fail-closed (`BLOCK`)** when `GuardrailConfig.fail_closed_on_gateway_error=True`.

## Future Runway (Deferred Phase 6 — Not Yet Active)

`POST_OUTPUT` remains strictly Tier 0/1 deterministic (0 LLM judge calls) throughout Phases 1–5, with `max_judge_calls_per_turn=1` reserved for `PRE_INPUT`. The schema (`PolicySpec.behavioral_rules`, `TurnEvidence.entity_facts`, `TurnEvidence.vocabularies_seen`, `provenance.detect_vocabulary_collisions`, `JudgeRequest.draft_reply`) is intentionally designed to support a future **Phase 6** batched `POST_OUTPUT` Tier 2 semantic judge without breaking core interfaces:

- **`tdaq_guardrails.llm.compactor` (`<= 1,200` input tokens):** Compact structured digest of `TurnEvidence` (`envelopes`, `entity_facts`, active vocabulary collisions, and triggered `behavioral_rules`).
- **Batched `POST_OUTPUT` semantic rubrics (escalate-only):**
  - Entity-attribution swaps (e.g., swapping states or metrics between two controllers present in tool output).
  - Semantic caveat and unavailability fidelity beyond deterministic keyword disclosure.
  - Cross-vocabulary collision enforcement (ADR-004 tokens like `rc.fsm:RUNNING` vs `pmg.process:RUNNING`).
  - Declarative `PolicySpec.behavioral_rules` adherence.

## Consequences

- Process 1 MCP servers and Tier 1 offline evaluations retain zero LLM SDK overhead and deterministic millisecond execution.
- Process 2 clients gain end-to-end layered protection from server redaction through `PRE_INPUT`, `PRE_TOOL`, `POST_TOOL`, and `POST_OUTPUT`, with zero extra tokens spent on normal benign TDAQ queries.
- All dependency boundaries (including `openai` confinement to `tdaq_guardrails.llm.client`) are verified mechanically on every CI run by 11 `import-linter` contracts.
