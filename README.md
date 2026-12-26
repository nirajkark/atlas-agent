# ATLAS TDAQ AI Agents (Read-Only MCP Platform)

Modular, read-only **Model Context Protocol (MCP)** platform for ATLAS TDAQ online services, structured as a unified `uv` workspace aligned with the CERN DAQ deliverables (`DAQ-WP1` through `DAQ-WP4`).

## CERN Deliverable & Workspace Map

| Deliverable / Legacy Path | Workspace Path | Python Package | Role & Data Tier |
|---|---|---|---|
| `DAQ-WP2` *(was `common/`)* | `packages/tdaq-contracts/` | `tdaq_contracts` | Zero-I/O schemas (`ProvenanceEnvelope`, 4-value `EffectClass`, WP2 semantic vocabularies & collision gate) |
| `DAQ-WP2` *(was `common/`)* | `packages/tdaq-runtime/` | `tdaq_runtime` | Shared server `core/` (zero LLM deps) + `[agent]` extra (`guardrails/` + `agent/` loop, bridge, CLI, trace) |
| `DAQ-WP3` *(was `daq1/`)* | `services/is_live/` | `tdaq_is_live` | **Tier 3:** Live IS via Webis (`HTTP GET`), 10 read-only MCP tools + CLI (`tdaq-is-live`) |
| `DAQ-WP4` *(was `daq2/`)* | `services/is_archive/` | `tdaq_is_archive` | **Tier 2:** Archived IS via P-BEAST (`HTTPS GET` + CERN CA), 18 read-only MCP tools + CLI (`tdaq-is-archive`) |
| Evaluations *(was `benchmarks/`)* | `evals/` | — | Tier 1 offline PR gate (`evals/runners/offline.py`) + Tier 2 live multi-model benchmark (`evals/runners/live.py`) |

---

## Directory Structure

```text
atlas-agent/
├── pyproject.toml                  # Unified uv workspace + ruff + mypy + import-linter
├── uv.lock                         # Single workspace lockfile
├── .env.example                    # Documented environment variables
├── CODEOWNERS                      # Per-package ownership
├── .github/workflows/              # Path-scoped CI (contracts, runtime, is_live, is_archive)
├── packages/
│   ├── tdaq-contracts/             # Pure Pydantic contracts & WP2 vocabulary collision gate
│   └── tdaq-runtime/               # core/ (zero LLM) + guardrails/ + agent/ ([agent] extra)
├── services/
│   ├── is_live/                    # Live IS MCP server & CLI (Webis)
│   └── is_archive/                 # Archived IS MCP server & CLI (P-BEAST)
├── evals/                          # Versioned datasets/v1, synthetic fixtures, offline & live runners
└── docs/                           # Architecture, benchmarking, ADRs, WP1/WP2 studies
```

---

## Quick Start

Requires Python `>= 3.13`, `uv`, and `AIGW_API_KEY` (via environment variable or root `.env` — see `.env.example`).

```bash
# Install all workspace packages and extras
uv sync --all-packages --all-extras
```

### 1. Live IS (`services/is_live` — formerly DAQ-1)
Open an SSH tunnel to Webis (e.g. port `8080`), then run:
```bash
uv run tdaq-is-live -v -w http://127.0.0.1:8080
# Reproducibility mode (history OFF):
uv run tdaq-is-live --no-history -v -m gpt-oss-20b
# Standalone MCP server (stdio or Streamable HTTP):
uv run tdaq-is-live-server --transport http --host 127.0.0.1 --port 8001
```

### 2. Archived IS (`services/is_archive` — formerly DAQ-2)
With CERN network / eduVPN active:
```bash
uv run tdaq-is-archive -v
# Reproducibility mode (history OFF):
uv run tdaq-is-archive --no-history -v -m qwen3.8-27b-fp16
# Standalone MCP server (stdio or Streamable HTTP):
uv run tdaq-is-archive-server --transport http --host 127.0.0.1 --port 8002
```

### 3. Run Offline Tests, Lint & Governance Checks
```bash
# Architecture & lint gates
uv run lint-imports
uv run ruff check packages/ services/ evals/

# Full offline unit, collision & protocol-surface tests
uv run pytest packages/tdaq-contracts/tests packages/tdaq-runtime/tests services/is_live/tests services/is_archive/tests evals/tests

# Tier 1 offline eval suite (<10s, 0 LLM calls)
uv run python -m evals.runners.offline --scope all
```
