# Onboarding Guide: Adding a New ATLAS TDAQ Service

This runbook explains how a service team adds a new read-only MCP service (such as `pmg`, `config_oks`, or `ers`) to the target `uv` workspace architecture defined in [PRODUCTION_ARCHITECTURE.md](PRODUCTION_ARCHITECTURE.md).

> **Prerequisite:** This guide targets the restructured `uv` workspace (`packages/tdaq-contracts`, `packages/tdaq-runtime`, `services/*`, `evals/`). Do **not** create empty placeholder folders before a team is assigned and has read-only backend access plus verified field schemas.

---

## 1. Pre-Flight Checklist (Before Writing Code)

1. **Confirm read-only data tier and backend path** (see [WP1-IS §10.1](wp1/WP1-InformationService.md#L501-L518) and [WP1-RC/PMG §7](wp1/WP1-RunControl-ProcessManagement.md#L744-L754)):
   - **Tier 1 (Static config):** OKS files (offline native reader) or `webis_server` REST (for a running partition).
   - **Tier 2 (Archive):** P-BEAST REST or ERS Splunk/DB REST (HTTPS `GET`, bundled CERN CA or approved CERN auth).
   - **Tier 3 (Live):** `webis_server` REST (read-only by default). Avoid creating bespoke CORBA/IPC control-plane gateways for read-only work.
2. **Verify every field name, unit, and enum against live data or TDAQ source code.** Follow the zero-unverified-heuristics rule in [ASSUMPTIONS_FOR_SUPERVISOR.md §3](ASSUMPTIONS_FOR_SUPERVISOR.md#L40-L52): any unconfirmed threshold, enum, or mapping goes into the supervisor register — never silently hardcoded.
3. **Check `tdaq-contracts` vocabularies** for state-name collisions with existing services (`rc.fsm`, `rc.supervision`, `pmg.process`, `ers.issue`, `is.generic`, `oks.config`).

---

## 2. Step-by-Step Service Setup

### Step 1 — Create the Service Package Under `services/<name>/`

Use a clear semantic name (`pmg`, `config_oks`, `ers`) and Python package `tdaq_<name>`:

```text
services/<name>/
├── pyproject.toml               # Base: tdaq-contracts, tdaq-runtime, fastmcp, httpx (NO LLM deps!)
│                                # Extra [cli]: tdaq-runtime[agent]
├── README.md
├── src/tdaq_<name>/
│   ├── __init__.py
│   ├── config.py                # Lazy env settings (URL, timeouts, CA bundle)
│   ├── client.py                # Read-only HTTP/backend client (GET-only, follow_redirects=False)
│   ├── aliases.py               # Optional service-owned operator shorthand
│   ├── validation.py            # Input validation against real backend lists + typo suggestions
│   ├── tools/
│   │   ├── __init__.py
│   │   └── ...                  # Group tools logically (discovery, diagnostics, etc.)
│   ├── server.py                # Thin FastMCP entrypoint (--transport stdio|http)
│   ├── prompt.py                # Service-scoped system prompt & vocabulary
│   └── agent.py                 # Thin standalone CLI entrypoint (~40 LOC) -> tdaq_runtime.agent.cli
└── tests/
    ├── conftest.py              # Clean package imports (no sys.path.insert)
    ├── test_client.py
    ├── test_validation.py
    ├── test_tools.py            # Includes protocol-surface probe (readOnlyHint, EffectClass, zero LLM imports)
    └── test_agent.py
```

Add `"services/<name>"` to `[tool.uv.workspace].members` in the root `pyproject.toml` and regenerate the single workspace `uv.lock`.

### Step 2 — Register Semantic Vocabularies & Pass the Collision Test ([ADR-004](adr/ADR-004-vocabulary-registry-and-collision-test.md))

If your service emits domain state tokens (e.g., `pmg.process`, `ers.issue`, `oks.config`):
1. Register the vocabulary in `packages/tdaq-contracts/src/tdaq_contracts/vocabularies.py` with:
   - `vocabulary_id` (e.g., `VocabularyId.PMG_PROCESS`)
   - every valid token, published display string, numeric code (where applicable), and one-line operational meaning
   - explicit declared collisions if any token string overlaps another vocabulary (e.g., `RUNNING`, `ABSENT`, `NOTAV`, `REQUESTED`, `EXITED`, `FAILED`).
2. Run `packages/tdaq-contracts/tests/test_collision.py`. If a new token collides with an existing vocabulary without a distinct meaning string and explicit registration, the build will fail until resolved.

### Step 3 — Implement Read-Only Tools With `EffectClass` & `ProvenanceEnvelope`

1. Register every tool through `tdaq_runtime.core.tooling.read_only_tool(mcp, ServiceError, error_as_dict)` with an explicit `effect` ([ADR-005](adr/ADR-005-four-value-effect-taxonomy.md)):
   - `EffectClass.READ` — bounded single-object or metadata lookup.
   - `EffectClass.READ_HEAVY` — bounded multi-object scan or filtered search (must enforce explicit caps and report `caveats` when truncated).
   - `EffectClass.SUBSCRIBE` and `EffectClass.MUTATE` are rejected at registration time in read-only builds.
2. Use `tdaq_runtime.core.tooling.parallel_map()` for any concurrent backend calls so `-v` verbose mode captures every worker thread's queries.
3. Return `ProvenanceEnvelope`-compliant dictionaries:
   - Always set `available: bool` (`False` for any missing/invalid/unreachable item — never infer a state like `"not running"`).
   - Populate `tier` (`1`, `2`, or `3`), `vocabulary`, dual-zone `time` via `tdaq_runtime.core.formatting.describe()`, `source`, `caveats`, and `not_answered` when a known sub-question belongs to another service.
4. Support both MCP transports in `server.py`: `stdio` (default) and `--transport http` (FastMCP Streamable HTTP).

### Step 4 — Wire Isolation Rules, Ownership & CI

1. **`import-linter` (root `pyproject.toml`):** Add `tdaq_<name>` to the service-isolation contract forbidding imports to/from sibling services (`tdaq_is_live`, `tdaq_is_archive`, etc.) and forbidding server modules from importing `tdaq_runtime.agent`, `tdaq_runtime.guardrails`, or any LLM SDK.
2. **Protocol-surface test (`tests/test_tools.py`):** Assert every registered tool has `readOnlyHint=True`, `destructiveHint=False`, `idempotentHint=True`, valid `EffectClass`, and that importing `tdaq_<name>.server` loads zero LLM libraries (`langchain`, `langgraph`, `openai`).
3. **`CODEOWNERS`:** Add `services/<name>/` and `evals/datasets/v1/<name>/` under your team handle.
4. **Path-scoped CI:** Add `.github/workflows/ci-<name>.yml` triggered on `services/<name>/**`, running `ruff`, `mypy`, `lint-imports`, `pytest`, and `evals/runners/offline.py --scope <name>`.

### Step 5 — Add Offline Fixtures & Versioned Evals ([ADR-008](adr/ADR-008-two-tier-evaluation-architecture.md))

1. Add **synthetic/redacted** backend fixtures under `evals/fixtures/<name>/` (never commit raw CERN recordings containing real hostnames or internal app names; see [`.gitignore`](../.gitignore#L42-L57)).
2. Add versioned datasets under `evals/datasets/v1/<name>/`:
   - `single_turn.yaml`: valid queries, missing/typo inputs, out-of-scope abstention (`not_answered`), and boundary caps.
   - `multi_turn.yaml`: follow-up carry-over, clarification replies, topic pivots, `history=off` isolation, and (for live Tier 3 services) live-freshness re-checks.

---

## 3. Service-Specific Requirements From WP1 Studies

Use these verified domain constraints from `docs/wp1/` when building the three remaining TDAQ services:

### `services/pmg` — Process Management ([WP1-RC/PMG §4–8](wp1/WP1-RunControl-ProcessManagement.md#L396-L894))
- **Vocabulary:** Tag every process status with `vocabulary="pmg.process"` (`NOTAV`, `REQUESTED`, `LAUNCHING`, `CREATED`, `RUNNING`, `EXITED`, `SIGNALED`, `FAILED`, `SYNCERROR`) and include both numeric `code` and published string (`"failure"` vs `FAILED`).
- **Staleness & derived metrics:** Document PMG's 15 s IS publication cadence in `caveats`/metadata; difference cumulative CPU counters over a declared window rather than returning raw monotonic counters.
- **Safety boundaries:** Refuse `link_client` (`EffectClass.SUBSCRIBE`) and never expose unbounded `procFiles` text dumps (untrusted production output is a prompt-injection surface).

### `services/config_oks` — Configuration / OKS ([WP1-IS §10.1](wp1/WP1-InformationService.md#L505-L511), [WP2 §8.5](wp2/WP2-LiteratureReview-AgenticArchitectures.md#L348))
- **MCP Resources first:** Expose static, addressable partition/segment/application topology as MCP **Resources** (`@mcp.resource(...)`) alongside read-only lookup tools (`tier=1`, `vocabulary="oks.config"`).
- **Offline vs. running partition:** Use `webis_server` REST when reading configuration of a running partition, or an offline OKS reader when no partition is running.

### `services/ers` — Error Reporting System ([WP1-ERS §10](wp1/WP1-ErrorReportingSystem.md#L598-L690))
- **Volume-control layer (critical):** At up to 10⁴ issues/second, **never** expose unbounded raw issue retrieval. Make `summarise_issues` (grouped by `msgID` + application, returning counts, first/last seen, and exemplar `gh`) the default entry point; require explicit narrowing predicates (time/run window + severity/partition/app/`msgID`) on `find_issues` (`EffectClass.READ_HEAVY`).
- **Causal chains:** Reconstruct causal chains via `get_issue_chain(gh)` ordered by `chained` rather than dumping flat logs.
- **Mandatory structured caveats:** Always emit `caveats` documenting `throttling` (counts are **lower bounds**, never exact totals), `no_debug` (DEBUG is never transported), and `ingestion_filter` (absence in archive is not proof an error never occurred), plus `not_answered` for stack traces (local-only).
- **Safety boundary:** Classify `subscribe_live` (MTS live subscription) as `EffectClass.SUBSCRIBE` — refused in read-only builds.
