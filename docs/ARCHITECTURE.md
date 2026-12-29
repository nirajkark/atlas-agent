# ATLAS TDAQ Agents Architecture

This document describes the architecture of the ATLAS TDAQ read-only MCP platform across work packages **DAQ-WP2**, **DAQ-WP3**, and **DAQ-WP4**, including strict **Process 1 / Process 2 isolation** (see [ADR-009](adr/ADR-009-process-separation-mcp-servers-and-apps.md)), the **unified hybrid cost-aware guardrail pipeline** (see [ADR-010](adr/ADR-010-hybrid-cost-aware-guardrails.md)), and the runway for future FastAPI, Web UI, and multi-service orchestrator applications.

---

## 1. Two-Process Architecture

Every TDAQ data backend is served by an independent **Process 1 MCP Server** (`services/*`) with **zero LLM, guardrail, or terminal dependencies**. User-facing clients (**Process 2 Applications**, starting with `apps/cli/`) communicate with MCP servers exclusively over **MCP (`stdio` or Streamable HTTP)** using shared wire contracts (`packages/contracts/`).

```text
+-----------------------------------------------------------------------+
|  Process 2 — Applications & Headless Agent Runtime                    |
|                                                                       |
|  apps/cli (tdaq-is-live, tdaq-is-archive, readline REPL)              |
|  [Future: apps/api (FastAPI SSE), apps/web (UI), packages/orchestrator]
|       |                                                               |
|       +-- packages/agent       (LangGraph loop, bridge, events,       |
|       |                         session store, factory, registry,     |
|       |                         keys, trace — ZERO readline/TTY)      |
|       +-- packages/guardrails  (PolicySpec, GuardrailPipeline,        |
|       |                         Stage 1-4 deterministic gates,        |
|       |                         Typed Grounding v2; optional isolated |
|       |                         tdaq_guardrails.llm [PRE_INPUT judge])|
+-------+-------------------------------+-------------------------------+
        | MCP (stdio or Streamable HTTP)| MCP (stdio or Streamable HTTP)
        | JSON-RPC + ProvenanceEnvelope | JSON-RPC + ProvenanceEnvelope
        v  (packages/contracts)         v  (packages/contracts)
+-----------------------------------+   +-----------------------------------+
|  Process 1 — services/is_live     |   |  Process 1 — services/is_archive  |
|  tdaq-is-live-server (10 tools)   |   |  tdaq-is-archive-server (18 tools)|
|  + packages/server_core           |   |  + packages/server_core           |
|  (ZERO LLM / guardrails / TTY)    |   |  (ZERO LLM / guardrails / TTY)    |
+-----------------+-----------------+   +-----------------+-----------------+
                  | HTTP GET (?format=json)               | HTTPS GET (CERN CA)
                  v                                       v
        [ Webis -> Live IS ]                    [ P-BEAST REST API ]
             (Tier 3)                                 (Tier 2)
```

All boundaries above are enforced mechanically on every PR by `import-linter` (11 contracts in `pyproject.toml`).

---

## 2. Shared Workspace Packages (`packages/` — DAQ-WP2)

| Package | Responsibility | Enforced Boundaries |
|---|---|---|
| **`packages/contracts`** (`tdaq_contracts`) | Zero-I/O wire contract: `ProvenanceEnvelope` v1.0 (`tier`, `vocabulary`, `caveats`, `not_answered`), 4-value `EffectClass` ([ADR-005](adr/ADR-005-four-value-effect-taxonomy.md)), WP2 semantic vocabularies & collision gate ([ADR-004](adr/ADR-004-semantic-vocabularies-and-collision-gate.md)), dual-zone `describe()` (`Europe/Zurich` + `UTC`), and shared HTTP(S) `validate_http_url` / `redact_url_userinfo`. | Cannot import `server_core`, `guardrails`, `agent`, `cli`, or services. |
| **`packages/server_core`** (`tdaq_server_core`) | Process 1 MCP server toolkit: `read_only_tool` decorator (MCP read-only annotations, `EffectClass` enforcement & `meta["tdaq_effect"]` wire propagation, Stage 3A deterministic credential redaction & telemetry Unicode scrubbing in `sanitization.py`, 64 KB response cap, sanitized `_debug_queries` capture, optional `TDAQ_SERVER_LOG`), `parallel_map` with thread-local query buffer propagation, server-side `validation` / `normalization`, `config` (`env_str`, `env_float`), `topology` (`ROOT_CONTROLLER`), and shared `server_cli` parser. | Cannot import `guardrails`, `agent`, `cli`, LLM SDKs, `fastmcp`, or `readline`. |
| **`packages/guardrails`** (`tdaq_guardrails`) | Pure Process 2 guardrail core (`PolicySpec`, `GuardrailPipeline`, tiered `text_hygiene`, Stage 1 bounds/gates/escalation, Stage 2 schema-aware `tool_boundary`, Stage 3B `DATA_ONLY` spotlighting, `provenance` capture & caveat disclosure, Stage 4 `output_security`, generalized `freshness`, and Typed Grounding v2) plus an isolated optional `tdaq_guardrails.llm` subpackage (`tdaq-guardrails[llm]` extra) for the escalate-only Tier 2 `PRE_INPUT` semantic classifier ([ADR-010](adr/ADR-010-hybrid-cost-aware-guardrails.md); `POST_OUTPUT` Tier 2 judge is deferred to Phase 6). | Pure core cannot import `tdaq_guardrails.llm` or `openai`; only `tdaq_guardrails.llm.client` may import `openai`; entire package forbids `agent`, `cli`, `server_core`, `langchain*`, `langgraph`, `fastmcp`, and `readline`. |
| **`packages/agent`** (`tdaq_agent`) | Headless Process 2 runtime & shared service `profiles/` (`is_live`, `is_archive` prompts, policies, `known_partitions`, and MCP server configs): `bridge.mcp_tools`, `loop.run`, typed `events`, `session` (`SessionState`, `SessionStore`, `InMemorySessionStore`, `ToolResultRingBuffer`), `registry` (`McpServerConfig`, `build_transport`), stateless `factory` (`AgentConfig`, `build_agent`, `run_turn`, lazy `default_grounding_mode()`), `keys` (`MissingApiKeyError`), and contextvar-safe `trace`. | Cannot import `readline`, `tdaq_cli`, `tdaq_server_core`, or service packages. |

---

## 3. Text Hygiene vs. Server-Side Normalization

Input cleaning is split cleanly across the two processes:
- **Process 2 (`tdaq_guardrails.text_hygiene.normalize_user_text`)** runs at the top of `tdaq_agent.loop.run()` before input gates and LLM prompting. It converts CRLF/CR → LF, non-breaking/thin/zero-width spaces → ASCII space, curly apostrophes → `'`, and Unicode dashes/minus (`−02:00`) → `-` while preserving case, possessives (`'s`), newlines, and Markdown pipes (`|`).
- **Process 1 (`tdaq_server_core.normalization` + `validation`)** normalizes individual tool arguments (`strip_possessive`, case-insensitive matching against real Webis/P-BEAST partition/server/class lists, and Levenshtein `closest_matches` typo suggestions) while rejecting empty/placeholder values.

---

## 4. Process 1 MCP Services (`services/`)

### 4.1 `services/is_live/` (`tdaq_is_live` — Tier 3, DAQ-WP3)
- **Entrypoint:** `tdaq-is-live-server` (`tdaq_is_live.server`, default HTTP port `8001`).
- **Profiles:** `full` (10 tools: `discovery`, `run_control`, `run_params`, `counters`) and `run_control` (9 tools, omitting DF counters).
- **Backend protocol:** Read-only HTTP `GET` to Webis (`WEBIS_URL`, `?format=json`).
- **Structure:** `config.py`, `webis.py`, `aliases.py`, `validation.py`, `helpers.py`, `server.py`, and `tools/{discovery,run_control,run_params,counters}.py`.

### 4.2 `services/is_archive/` (`tdaq_is_archive` — Tier 2, DAQ-WP4)
- **Entrypoint:** `tdaq-is-archive-server` (`tdaq_is_archive.server`, default HTTP port `8002`).
- **Profiles:** `full` (18 tools: `discovery`, `run_control`, `history`, `metrics`) and `run_control` (13 tools, omitting `metrics`).
- **Backend protocol:** Read-only HTTPS `GET` to P-BEAST (`PBEAST_URL`, verified against bundled `services/is_archive/certs/cern-ca.pem`), enforcing `MAX_WINDOW = 2h` and explicit timezone/DST rules.
- **Structure:** Pure zero-HTTP domain layer in `domain/{catalog,series,timeutil}.py`; transport & validation in `config.py`, `pbeast.py`, `errors.py`, `validation.py`; shared bounds & query helpers in `limits.py`, `queries.py`; top-level tool handlers in `tools/{discovery,run_control,history,metrics}.py`.

---

## 5. Process 2 Clients & Future Runway

- **Current (`apps/cli/`):** `tdaq-is-live` and `tdaq-is-archive` wrap `tdaq_agent` + `tdaq_cli.repl` (`readline` isolated exclusively to `apps/cli/src/tdaq_cli/repl.py`), supporting both local `stdio` spawning and `--mcp-url http://...` Streamable HTTP connections.
- **FastAPI / Web UI runway:** Because `tdaq_agent` has zero `readline` imports, uses `MissingApiKeyError(RuntimeError)` instead of `SystemExit`, exposes `InMemorySessionStore` / `SessionStore`, streams structured `TurnEvent`s (including popped `_debug_queries`), builds `StreamableHttpTransport` via `McpServerConfig`, and constructs stateless agents via `AgentConfig` / `build_agent` / `run_turn`, a future `apps/api/` (FastAPI + SSE) and `apps/web/` (browser UI) or `packages/orchestrator/` (multi-MCP routing with `tool_prefix`) can mount directly on top of `tdaq_agent` without modifying Process 1 services.
