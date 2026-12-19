# ADR-003: Two-Package Shared Core (`tdaq-contracts` + `tdaq-runtime`) in One `uv` Workspace

- **Status:** Accepted (Target — Implement in Phases 1–2)
- **Baseline References:** `common/pyproject.toml`, `daq1/pyproject.toml`, `daq2/pyproject.toml`, `daq1/uv.lock`, `daq2/uv.lock`, `common/tdaq_common/validation.py` (L18–22), `common/tdaq_common/tdaq.py`

## Context

Inspection of branch `testing` (`a47a8fd`) revealed five structural coupling problems in the current `common/` + `daq1/` + `daq2/` layout:
1. **LLM dependency leakage into MCP servers:** `common/pyproject.toml`, `daq1/pyproject.toml`, and `daq2/pyproject.toml` all declare `langchain*`, `langgraph`, and `openai` as mandatory dependencies, forcing pure read-only MCP servers to install full LLM client stacks.
2. **Diverged lockfiles:** `daq1/uv.lock` and `daq2/uv.lock` resolve independently over relative `../common` (already drifted: `langchain-core` `1.8.4` in `daq1` vs. `1.8.5` in `daq2`; differing `fastmcp`/`httpx` lower bounds).
3. **Import-time TTY side-effects in MCP servers:** `common/tdaq_common/validation.py` (L18–22) runs `import readline; readline.parse_and_bind("set enable-bracketed-paste on")` at module import time even when imported by headless `stdio` MCP server subprocesses.
4. **Domain leakage in `common/`:** `tdaq.py` embeds Run Control/IS specifics (`ROOT_CONTROLLER`, unused `SERVICE_PARTITIONS`), and `vocabulary.py` mixes live IS, P-BEAST, and LHC terms — which will cause merge conflicts across five service teams.
5. **Cross-service `.env` coupling:** `daq1/agent.py` (L73) reads `../daq2/.env` and `daq2/agent.py` (L74) reads `../daq1/.env`.

In addition, verifying imports across `common/tdaq_common/` showed that none of the server-side helpers (`servers.py`, `provenance.py`, `validation.py`, `tdaq.py`) even import `fastmcp`; only `bridge.py` (agent-side) does.

## Decision

Consolidate into a **single `uv` workspace** with a single root `uv.lock` and split `common/` into two strictly layered shared packages:

1. **`packages/tdaq-contracts/`** *(third-party deps: `pydantic` and `tzdata` ONLY; zero I/O, zero `fastmcp`, zero LLM SDKs)*:
   - `provenance.py`: `ProvenanceEnvelope`, `Instant`, `Caveat`, `UnansweredItem`, `Tier`
   - `vocabularies.py`: WP2 semantic vocabulary registry + CI collision test ([ADR-004](ADR-004-vocabulary-registry-and-collision-test.md))
   - `effects.py`: 4-value `EffectClass` taxonomy ([ADR-005](ADR-005-four-value-effect-taxonomy.md))
2. **`packages/tdaq-runtime/`** *(base depends ONLY on `tdaq-contracts`; optional `[agent]` extra adds `fastmcp`, `langchain`, `langchain-openai`, `langgraph`, `openai`)*:
   - `core/` *(server-safe, zero LLM deps, zero `fastmcp`, zero `readline`)*: `tooling.py` (renamed from `servers.py`, with promoted `parallel_map`), `validation.py` (pure data validation only), `normalization.py`, `formatting.py` (`describe`, `sanitize_text`), `config.py`.
   - `guardrails/` *(`[agent]` extra)*: `input_gates.py`, `freshness.py`, `grounding.py`.
   - `agent/` *(`[agent]` extra)*: `bridge.py`, `loop.py` (split from `checks.py`), `cli.py` (deduplicated CLI + `readline` isolated here), `keys.py`, `trace.py`.

Each service (`services/is_live`, `services/is_archive`, future `pmg`/`config_oks`/`ers`) depends in its base `pyproject.toml` only on `tdaq-contracts`, `tdaq-runtime`, `fastmcp`, and its backend client (`httpx`), placing `tdaq-runtime[agent]` under an optional `[cli]` extra. Automated `import-linter` rules in root `pyproject.toml` enforce the dependency DAG on every PR.

## Alternatives Considered

- **Keep one flat `tdaq-common` package:** Simpler initially, but conflates immutable zero-I/O schemas (which future orchestrators, Web APIs, and eval harnesses need independently) with runtime server/agent plumbing.
- **Separate repositories per service:** Prevents unified contract validation and multiplies lockfile/CI maintenance for a small team.

## Consequences

- **Positive:** Pure MCP servers deploy with zero LLM packages and zero `readline` side-effects; one `uv.lock` prevents dependency drift; `tdaq-contracts` is independently consumable by all 5 services, future orchestrators, and `evals/`; cross-service `.env` reads disappear.
- **Tradeoff:** Slight upfront workspace `pyproject.toml` setup in Phase 2, offset by eliminating ~120 lines of duplicated agent/CLI code and per-service lockfile drift.
