# ADR-001: Semantic Service Naming (`is_live`, `is_archive` + Future Services)

- **Status:** Accepted (Target — Implement in Phase 2)
- **Baseline:** Branch `testing` @ `a47a8fd` (`daq1/`, `daq2/`)
- **Related:** [PRODUCTION_ARCHITECTURE.md](../PRODUCTION_ARCHITECTURE.md#cern-deliverable--target-service-naming-map-adr-001) · [ADDING_A_SERVICE.md](../ADDING_A_SERVICE.md)

## Context

On branch `testing`, the two existing services live under bare top-level folders `daq1/` and `daq2/`, with bare top-level modules (`server.py`, `agent.py`, `validation.py`). Those names originated from project work-package milestones (`DAQ-WP3` and `DAQ-WP4`). As the platform expands to cover all five ATLAS TDAQ online services, `daq1` and `daq2` sit awkwardly beside domain-named services (`pmg`, `config_oks`, `ers`) and do not communicate what each service owns, while bare top-level module names collide in multi-package imports and require `sys.path.insert` in tests and benchmarks (`daq1/tests/conftest.py` L5–6, `daq2/tests/conftest.py` L10–11, `benchmarks/run_benchmark.py` L46–47).

## Decision

Rename the two existing service directories and installable Python packages to explicit semantic domain names under `services/`:

| Current Path (`testing`) | Target Path | Target Python Package | Role & Data Tier |
|---|---|---|---|
| `daq1/` (`DAQ-WP3`) | `services/is_live/` | `tdaq_is_live` | Live Information Service via Webis (Tier 3) |
| `daq2/` (`DAQ-WP4`) | `services/is_archive/` | `tdaq_is_archive` | Archived Information Service via P-BEAST (Tier 2) |
| Future `DAQ-WP4` | `services/pmg/` | `tdaq_pmg` | Process Management (Tier 2/3) |
| Future `DAQ-WP4` | `services/config_oks/` | `tdaq_config_oks` | Configuration / OKS (Tier 1) |
| Future `DAQ-WP4` | `services/ers/` | `tdaq_ers` | Error Reporting System (Tier 2/3) |

Maintain an explicit CERN Deliverable Mapping Table in root `README.md` and `docs/PRODUCTION_ARCHITECTURE.md` so reviewers and supervisors can always trace `DAQ-1 / DAQ-WP3` → `is_live` and `DAQ-2 / DAQ-WP4` → `is_archive`.

## Alternatives Considered

- **Keep `services/daq1` (`tdaq_daq1`) and `services/daq2` (`tdaq_daq2`):** Preserves historical deliverable names verbatim, but forces every new contributor to memorize that `daq1` means live Webis and `daq2` means archived P-BEAST while sibling services use domain names (`pmg`, `config_oks`, `ers`).

## Consequences

- **Positive:** Self-documenting repository tree; collision-free Python imports (`tdaq_is_live`, `tdaq_is_archive`); eliminates all `sys.path.insert` hacks; clean tool prefixes (`is_live__`, `is_archive__`) when mounted together in a future orchestrator.
- **Migration cost:** One-time path/import move in Phase 2 plus updating CLI invocation docs and `BENCHMARKING.md` pointers.
