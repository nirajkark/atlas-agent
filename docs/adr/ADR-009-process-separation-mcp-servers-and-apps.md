# ADR-009: Process Separation Between MCP Servers (Process 1) and Apps (Process 2)

- **Status:** Accepted
- **Scope:** `packages/{contracts,server_core,guardrails,agent}`, `services/{is_live,is_archive}`, `apps/cli`, `pyproject.toml` (`[tool.importlinter]`)

## Context

Early prototypes bundled MCP servers, LangGraph agents, prompts, and `readline` CLI REPL code inside the same service packages (`daq1/`, `daq2/`) and a single `tdaq-runtime` package. That coupling caused three problems:

1. MCP servers carried optional LLM/CLI dependencies and risked leaking `readline` or LLM SDKs into backend deployments.
2. Terminal-specific assumptions (`readline`, `print()` verbose logging, `SystemExit` on missing API keys, module-level `TRACE`/`POLICY` globals) blocked embedding the agent runtime in a multi-user FastAPI backend, Web UI, or multi-service orchestrator.
3. Sharing backend helpers with client apps blurred the MCP protocol boundary.

## Decision

1. **Split shared libraries into four single-responsibility packages under `packages/`:**
   - `tdaq_contracts`: pure wire schemas, effects, vocabularies, dual-zone time formatting, and HTTP(S) URL validation/redaction.
   - `tdaq_server_core`: Process 1 MCP server toolkit including Stage 3A deterministic credential redaction, telemetry Unicode scrubbing, and `meta["tdaq_effect"]` propagation (zero LLM, `fastmcp`, or `readline` imports; see [ADR-010](ADR-010-hybrid-cost-aware-guardrails.md)).
   - `tdaq_guardrails`: pure Process 2 guardrail core (`PolicySpec`, `GuardrailPipeline`, Stage 1–4 deterministic gates, and generalized Typed Grounding v2 — zero LLM, HTTP, or `readline` imports) plus an isolated optional `tdaq_guardrails.llm` adapter (`tdaq-guardrails[llm]` extra, confining `openai` strictly to `tdaq_guardrails.llm.client`; see [ADR-010](ADR-010-hybrid-cost-aware-guardrails.md)).
   - `tdaq_agent`: headless Process 2 runtime **and shared service `profiles/`** (`is_live` and `is_archive` prompts, policies, partition discovery, and MCP transport configs alongside `bridge`, `loop`, typed `events`, `session` store, `registry`, stateless `factory`, `MissingApiKeyError`, and `trace` — strictly zero `readline` or service imports).
2. **Make `services/is_live` and `services/is_archive` pure Process 1 MCP servers:**
   - Expose only MCP server entrypoints (`tdaq-is-live-server`, `tdaq-is-archive-server`) supporting `--transport stdio|http` and `--profile full|run_control`.
   - Depend only on `tdaq-contracts`, `tdaq-server-core`, `fastmcp`, and `httpx`.
3. **Keep `apps/cli/` (`tdaq_cli`) as a thin Process 2 terminal wrapper & `readline` REPL:**
   - Delegates prompts, policies, and agent creation to `tdaq_agent.profiles`, owning only CLI argument parsing, `readline` REPL, and exit-code handling.
   - Communicates with Process 1 servers strictly over MCP (`stdio` subprocess or `--mcp-url` Streamable HTTP), never via Python imports of `tdaq_is_live`, `tdaq_is_archive`, or `tdaq_server_core`.
4. **Enforce all boundaries mechanically via `import-linter` (11 contracts in `pyproject.toml`, including preventing `tdaq_evals` from importing `tdaq_cli` or `readline`, forbidding `tdaq_guardrails.llm` in `tdaq_evals.offline`, and confining `openai` inside `tdaq_guardrails` strictly to `tdaq_guardrails.llm.client`; see [ADR-010](ADR-010-hybrid-cost-aware-guardrails.md)).**

## Consequences

- Process 1 MCP servers can be deployed independently as lightweight containers/services over Streamable HTTP with zero LLM or terminal dependencies.
- Future Process 2 applications (`apps/api` FastAPI SSE server, `apps/web` browser UI, `packages/orchestrator`) can build directly on `tdaq_agent` + `tdaq_guardrails` + `tdaq_contracts` without touching Process 1 services or duplicating business logic.
