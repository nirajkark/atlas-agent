# ATLAS TDAQ AI Agents (Read-Only MCP Platform)

Modular, read-only **Model Context Protocol (MCP)** platform for ATLAS TDAQ online services, structured as a unified `uv` workspace aligned with the CERN DAQ deliverables (`DAQ-WP1` through `DAQ-WP4`) and prepared for future FastAPI, Web UI, and multi-service orchestrator applications.

## CERN Deliverable & Workspace Map

| Deliverable | Workspace Path | Python Package | Role & Data Tier |
|---|---|---|---|
| `DAQ-WP2` | `packages/contracts/` | `tdaq_contracts` | Zero-I/O wire schemas (`ProvenanceEnvelope` v1.0, 4-value `EffectClass`, WP2 semantic vocabularies & collision gate, dual-zone `describe()`, URL validation/redaction) |
| `DAQ-WP2` | `packages/server_core/` | `tdaq_server_core` | Process 1 shared MCP server toolkit (`read_only_tool`, payload caps, `parallel_map`, query capture, server-side input validation/normalization, shared server CLI parser). Zero LLM/TTY deps. |
| `DAQ-WP2` | `packages/guardrails/` | `tdaq_guardrails` | Pure Process 2 pre-LLM & post-LLM guardrails (`text_hygiene`, `input_gates`, `freshness`, Typed Grounding v2). Zero LLM/HTTP/TTY deps. |
| `DAQ-WP2` | `packages/agent/` | `tdaq_agent` | Headless Process 2 LangGraph runtime & service `profiles/` (prompts, policies, `bridge`, `loop`, `events`, `session`, `factory`, `registry`, `keys`, `trace`). Zero `readline`/TTY deps; shared by CLI, FastAPI, and `evals`. |
| `DAQ-WP3` | `services/is_live/` | `tdaq_is_live` | **Tier 3 (Process 1):** Pure read-only MCP server for live IS via Webis (`HTTP GET`), 10 tools (`tdaq-is-live-server`). |
| `DAQ-WP4` | `services/is_archive/` | `tdaq_is_archive` | **Tier 2 (Process 1):** Pure read-only MCP server for archived IS via P-BEAST (`HTTPS GET` + CERN CA), 18 tools (`tdaq-is-archive-server`). |
| `DAQ-WP3/4` | `apps/cli/` | `tdaq_cli` | **Process 2:** Thin interactive terminal CLI wrappers & `readline` REPL (`tdaq-is-live`, `tdaq-is-archive`), delegating prompts/policies to `tdaq_agent.profiles`. |
| Evaluations | `evals/` | `tdaq_evals` | Tier 1 offline PR gate (`tdaq-eval-offline`) + Tier 2 live multi-model benchmark (`tdaq-eval-live`). Zero `tdaq-cli`/`readline` deps. |

---

## Directory Structure

```text
atlas-agent/
├── pyproject.toml                  # Unified uv workspace + ruff + mypy + import-linter (9 contracts)
├── uv.lock                         # Single workspace lockfile
├── .env.example                    # Documented environment variables
├── CODEOWNERS                      # Per-package ownership
├── .github/workflows/              # Path-scoped CI (contracts, packages, cli, is_live, is_archive)
├── packages/
│   ├── contracts/                  # Pure Pydantic schemas, URL helpers, time formatting & collision gate
│   ├── server_core/                # Process 1 MCP server toolkit (zero LLM, zero fastmcp)
│   ├── guardrails/                 # Client-side text hygiene, input gates, freshness, Typed Grounding v2
│   └── agent/                      # Headless LangGraph runtime + shared service profiles/prompts
├── services/
│   ├── is_live/                    # Pure Process 1 MCP server for Live IS (Webis)
│   └── is_archive/                 # Pure Process 1 MCP server for Archived IS (P-BEAST)
├── apps/
│   └── cli/                        # Thin Process 2 interactive CLI entrypoints & readline REPL
├── evals/                          # tdaq-evals: versioned datasets/v1, synthetic fixtures, offline & live runners
├── docs/                           # Architecture, benchmarking, supervisor assumptions, ADRs, WP1/WP2 studies
└── provided/                       # Reference specifications & ATLAS Run Status materials
```

---

## Quick Start

Requires Python `>= 3.13`, `uv`, and `AIGW_API_KEY` (via environment variable or root `.env` — see `.env.example`).

```bash
# Install all workspace packages and extras
uv sync --all-packages --all-extras
```

### 1. Live IS (`services/is_live` + `apps/cli`)
Open an SSH tunnel to Webis (e.g. port `8080`), then run:
```bash
uv run tdaq-is-live -v -w http://127.0.0.1:8080
# Reproducibility mode (history OFF):
uv run tdaq-is-live --no-history -v -m gpt-oss-20b
# Standalone Process 1 MCP server (stdio or Streamable HTTP):
uv run tdaq-is-live-server --transport http --host 127.0.0.1 --port 8001
# Connect CLI to an already-running HTTP MCP server:
uv run tdaq-is-live --mcp-url http://127.0.0.1:8001/mcp -v
```

### 2. Archived IS (`services/is_archive` + `apps/cli`)
With CERN network / eduVPN active:
```bash
uv run tdaq-is-archive -v
# Reproducibility mode (history OFF):
uv run tdaq-is-archive --no-history -v -m qwen3.8-27b-fp16
# Standalone Process 1 MCP server (stdio or Streamable HTTP):
uv run tdaq-is-archive-server --transport http --host 127.0.0.1 --port 8002
# Connect CLI to an already-running HTTP MCP server:
uv run tdaq-is-archive --mcp-url http://127.0.0.1:8002/mcp -v
```

### 3. Run Offline Tests, Lint, Governance & Evals
```bash
# Architecture boundaries, lint, and static type gates
uv run lint-imports
uv run ruff check packages/ services/ apps/ evals/
uv run mypy packages/contracts/src packages/server_core/src packages/guardrails/src packages/agent/src services/is_live/src services/is_archive/src apps/cli/src evals/src

# Full offline unit, collision, and protocol-surface tests
uv run pytest packages/contracts/tests packages/server_core/tests packages/guardrails/tests packages/agent/tests services/is_live/tests services/is_archive/tests apps/cli/tests evals/tests

# Tier 1 offline eval suite (<10s, 0 LLM calls)
uv run tdaq-eval-offline --scope all

# Tier 2 live multi-model benchmark (requires CERN VPN / Webis + AIGW_API_KEY)
uv run tdaq-eval-live --service is_archive --model qwen3.8-27b-fp16 --repeats 3
```
