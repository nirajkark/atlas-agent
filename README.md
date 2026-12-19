# ATLAS TDAQ AI Agents (Read-Only MCP Framework)

Modular, read-only **Model Context Protocol (MCP)** agents for ATLAS DAQ online services, built strictly around the DAQ deliverables in `Technical Project Description and Deliverables.pdf` (DAQ-WP1 through DAQ-WP4):

- **`common/` (DAQ-WP2):** Reusable read-only MCP framework (`read_only_tool`, case-insensitive input validation, table-paste guard, LLM request timestamp logging, backend HTTP query debugging, and grounding verification).
- **`daq1/` (DAQ-WP3):** Standalone MCP server (10 tools) & CLI agent for **current Information Service (IS)** data via **Webis** (TDAQ-release agnostic; no PMG). *Target name in production refactor: `services/is_live` (`tdaq_is_live`).*
- **`daq2/` (DAQ-WP4):** Standalone MCP server (18 tools) & CLI agent for **archived IS data** via **P-BEAST** (strictly factual; no unverified heuristics or meaning-layer rules). *Target name in production refactor: `services/is_archive` (`tdaq_is_archive`).*
- **`benchmarks/`:** Multi-repeat consistency, robustness, latency, and RSS memory benchmark runner across CERN AI Gateway models.
- **`docs/`:**
  - [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Deliverable 1: current `testing` branch architecture, protocols, and shared framework.
  - [docs/PRODUCTION_ARCHITECTURE.md](docs/PRODUCTION_ARCHITECTURE.md) — Target production architecture, `uv` workspace repository structure, file migration map, Grounding v2, two-tier `evals/`, and phased roadmap.
  - [docs/END_TO_END_ARCHITECTURE.md](docs/END_TO_END_ARCHITECTURE.md) — Detailed end-to-end specification: trust zones, Pydantic contracts, 10-stage request pipeline, retry/freshness/grounding mechanics, multi-turn flows, and Phase 3 5-service scaling.
  - [docs/adr/README.md](docs/adr/README.md) — Architectural Decision Records (`ADR-001` through `ADR-008`).
  - [docs/ADDING_A_SERVICE.md](docs/ADDING_A_SERVICE.md) — Step-by-step onboarding guide for future services (`pmg`, `config_oks`, `ers`).
  - [docs/BENCHMARKING.md](docs/BENCHMARKING.md) — Deliverable 2: benchmarking protocol and results table.
  - [docs/ASSUMPTIONS_FOR_SUPERVISOR.md](docs/ASSUMPTIONS_FOR_SUPERVISOR.md) — explicit register of every remaining parameter/mapping awaiting supervisor verification.

### CERN Deliverable → Target Service Naming Map

| Work Package / Current Folder (`testing`) | Target Service Folder (`ADR-001`) | Target Python Package | TDAQ Role & Data Tier |
|---|---|---|---|
| `DAQ-WP2` / `common/` | `packages/tdaq-contracts/` + `packages/tdaq-runtime/` | `tdaq_contracts`, `tdaq_runtime` | Shared contracts, WP2 vocabularies, core server tooling, agent guardrails & CLI |
| `DAQ-WP3` / `daq1/` | `services/is_live/` | `tdaq_is_live` | Live Information Service via Webis (Tier 3) |
| `DAQ-WP4` / `daq2/` | `services/is_archive/` | `tdaq_is_archive` | Archived Information Service via P-BEAST (Tier 2) |
| Future `DAQ-WP4` | `services/pmg/` | `tdaq_pmg` | Process Management (Tier 2/3) |
| Future `DAQ-WP4` | `services/config_oks/` | `tdaq_config_oks` | Configuration / OKS as MCP Resources (Tier 1) |
| Future `DAQ-WP4` | `services/ers/` | `tdaq_ers` | Error Reporting System — Splunk / MTS (Tier 2/3) |

---

## Directory Structure

```
atlas-agent/
├── common/                 # Reusable read-only MCP framework (DAQ-WP2)
│   ├── tdaq_common/        # servers, validation, bridge, checks, grounding, tdaq, keys, trace
│   └── tests/
├── daq1/                   # Standalone Live IS (Webis) MCP server & CLI agent
│   ├── webis.py
│   ├── validation.py
│   ├── server.py
│   ├── agent.py
│   └── tests/
├── daq2/                   # Standalone Archived IS (P-BEAST) MCP server & CLI agent
│   ├── pbeast.py
│   ├── timeutil.py
│   ├── validation.py
│   ├── catalog.py
│   ├── series.py
│   ├── server.py
│   ├── agent.py
│   └── tests/
├── benchmarks/             # Multi-repeat consistency, robustness & performance benchmarks
└── docs/                   # Architecture, benchmarking protocol, and supervisor assumptions list
```

---

## Quick Start

Both agents require Python >= 3.13 (`uv`) and `AIGW_API_KEY` (via environment variable or `daq1/.env` / `daq2/.env`).

### 1. DAQ-1 — Live IS via Webis
Open an SSH tunnel to Webis (e.g. port `8080`), then run:
```bash
uv run --directory daq1 python agent.py -v -w http://127.0.0.1:8080
# Reproducibility mode (history OFF, custom gateway model):
uv run --directory daq1 python agent.py --no-history -v -m <model-name>
```

### 2. DAQ-2 — Archived IS via P-BEAST
With CERN network / eduVPN active:
```bash
uv run --directory daq2 python agent.py -v
# Reproducibility mode (history OFF, custom gateway model):
uv run --directory daq2 python agent.py --no-history -v -m <model-name>
```

### 3. Run Offline Unit Tests
```bash
uv run --directory daq1 pytest ../common/tests tests
uv run --directory daq2 pytest tests
```
