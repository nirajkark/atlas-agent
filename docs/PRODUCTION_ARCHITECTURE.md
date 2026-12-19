# ATLAS TDAQ Read-Only AI Agent Platform — Target Production Architecture

| Field | Value |
|---|---|
| **Baseline Codebase** | Branch `testing` @ commit `a47a8fd` (`88` offline unit tests: `66` common + `daq1`, `22` `daq2`) |
| **Status** | Target Production Blueprint (Documentation Only — Not Yet Implemented in Code) |
| **Work Packages** | DAQ-WP2 (Shared Framework), DAQ-WP3 (`daq1` → `is_live`), DAQ-WP4 (`daq2` → `is_archive` & Future Services) |
| **Related Docs** | [Current State Architecture](ARCHITECTURE.md) · [End-to-End Architecture Spec](END_TO_END_ARCHITECTURE.md) · [ADRs](adr/README.md) · [Adding a Service](ADDING_A_SERVICE.md) · [Benchmarking](BENCHMARKING.md) · [Supervisor Assumptions](ASSUMPTIONS_FOR_SUPERVISOR.md) |

> **Important distinction:** Everything under **Section 1** documents the **verified current state** on branch `testing` (`a47a8fd`). Sections **2–8** specify the **target production architecture** to be implemented incrementally in Phases 1–2 (with Phase 3 explicitly deferred until triggered). Do not treat target file paths or classes as already present in code until their corresponding implementation phase lands.

---

## 1. Verified Current State (`testing` @ `a47a8fd`) & Defect Inventory

### 1.1 Current Baseline Facts (Verified Against Repository)

| Component | Current Path (`testing`) | Verified Metrics & Characteristics |
|---|---|---|
| **Shared framework** | `common/tdaq_common/` | 10 modules (`bridge.py` 52 LOC, `checks.py` 185 LOC, `grounding.py` 297 LOC, `keys.py` 40 LOC, `provenance.py` 34 LOC, `servers.py` 167 LOC, `tdaq.py` 47 LOC, `trace.py` 73 LOC, `validation.py` 185 LOC, `vocabulary.py` 44 LOC). Pulls LLM SDKs (`langchain-core`, `langgraph`, `openai`) into `common/pyproject.toml`. **Zero unit tests for `bridge.py`.** |
| **Live IS (DAQ-1)** | `daq1/` | **10 `@tool` functions** in `daq1/server.py` (665 LOC); `daq1/agent.py` (211 LOC). Own `uv.lock` (`langchain-core` 1.8.4). Queries `GET /info/current` on every partition-scoped call (no partition cache). Reads `../daq2/.env` as API-key fallback (`daq1/agent.py` L73). |
| **Archived IS (DAQ-2)** | `daq2/` | **18 `@tool` functions** in `daq2/server.py` (979 LOC); `daq2/agent.py` (172 LOC). Own `uv.lock` (`langchain-core` 1.8.5). 300 s metadata cache in `daq2/validation.py` (L16). Reads `../daq1/.env` as API-key fallback (`daq2/agent.py` L74). |
| **Benchmarks** | `benchmarks/` | `run_benchmark.py` (157 LOC), 9 single-turn questions in `questions_daq1.json`, 9 single-turn questions in `questions_daq2.json`. Hardcodes `history=None` (`run_benchmark.py` L68), writes JSON only (`run_benchmark.py` L152), measures agent RSS only (no MCP server child RSS), and does not assert answer correctness. |
| **Offline tests** | `common/tests/`, `daq1/tests/`, `daq2/tests/` | **88 passing offline tests** (`66` in `daq1/tests` + `common/tests`, `22` in `daq2/tests`). Test `conftest.py` files and `benchmarks/run_benchmark.py` rely on `sys.path.insert`. |

### 1.2 Verified Defects & Cleanup Items to Fix in Phases 1–2

Every defect below was verified directly against `testing` (`a47a8fd`):

| Severity | Location (`testing`) | Verified Issue & Impact | Target Fix Phase |
|---|---|---|---|
| **High** | `common/tdaq_common/checks.py` (L141–155) | On gateway 5xx (`gateway_error`), `messages` resets without `prior` (wiping conversation history mid-turn), **and** L154 still slices `turn_msgs = msgs[len(prior):]`. With history on, `turn_msgs` can be empty even when the retry called tools, causing `used=False` so grounding is skipped or a valid reply is wrongly tagged `[Unverified]`. | Phase 1 |
| **High** | `common/tdaq_common/checks.py` (L36–42, L162–169) | `_TELEMETRY_CLAIM` misses `"ATLAS is still running"`, `"it is still RUNNING"`, `"ATLAS remains in RUNNING"`, `"It's running in Physics mode"`, `"in a fault state"`, `"fault=true"`, and the 6 STOP drain states (`ROIBSTOPPED`..`GTHSTOPPED`). Live follow-ups answered from stale Turn-1 memory slip past unchecked. | Phase 1 |
| **High** | `daq1/agent.py` (L201) & `daq2/agent.py` (L162) | History saving only skips replies starting with `[No answer`. Replies tagged `[Unverified: ...]` or `[Check: ...]` are saved into conversation history and pollute later turns. | Phase 1 |
| **High** | `daq1/validation.py` (L25–38) & `daq1/server.py` (L359–389, L642–644) | Commit `5632b6e` reports any unknown non-placeholder partition (including typos `"ATLASs"`, `"ATLS"`, `"ATLAS's"`, or `"4"`) as `available=True, present_in_is=False, running=False` (`"ATLASs is not running"`), contradicting `provenance.py`'s invariant (`available=false` means no value, never `"not running"`). Superseded by [ADR-002](adr/ADR-002-strict-unknown-partitions.md). | Phase 1 |
| **High** | `common/tdaq_common/grounding.py` (L20–23, L159–181) | Three verified grounding leaks: (1) trailing-zero tolerance (`0.5 * 10**zeros`) allows `"1000 Hz"` to pass against `1400`; (2) `SCALES` allows `run_number=512345` to validate `"Run 512"` (`×1e-3`); (3) error prose (`detail`) is not stripped, so limit numbers (`"between 1 and 100"`) validate fabricated numbers; (4) FSM states and booleans are not verified. | Phase 1 |
| **High** | `daq2` missing-timezone prompt adherence ([BENCHMARKING.md](BENCHMARKING.md#L53-L56)) | On *"Was ATLAS running at 08:00 on 20 October 2025?"*, `gpt-oss-20b` silently passed `timezone="CERN"` in 2/3 repeats instead of asking, bypassing server-side `timezone_required`. | Phase 1 |
| **Medium** | `common/tdaq_common/checks.py` (L102–106) | `_retry_messages()` pops trailing `ToolMessage`s without popping the preceding `AIMessage` carrying `tool_calls`, risking HTTP 400 errors on OpenAI-compatible gateways. | Phase 1 |
| **Medium** | `common/tdaq_common/checks.py` (L89–99, L154–160) | Grounding inspects only `turn_msgs`, causing false `[Check: ...]` flags when `history=on` follow-ups reference verified Turn-1 archived facts (`daq2`). | Phase 1 |
| **Medium** | `daq1/server.py` (L200–201, L448–449) | `ThreadPoolExecutor` workers omit `common_servers.bind_query_buffer(...)`, silently dropping `[webis] GET ...` logs in `-v` verbose mode (unlike `daq2/server.py` `_parallel_map` at L46–62). | Phase 1 |
| **Medium** | `common/tdaq_common/validation.py` (L18–22, L153–185) | Imports `readline` and runs `readline.parse_and_bind("set enable-bracketed-paste on")` at module import time — triggering interactive TTY side-effects inside headless MCP server subprocesses. | Phase 2 |
| **Medium** | `daq1/pyproject.toml`, `daq2/pyproject.toml`, `common/pyproject.toml` | Both `common` and service `pyproject.toml` files pull `langchain`/`langgraph`/`openai` into pure MCP servers; `daq1/uv.lock` and `daq2/uv.lock` have diverged (`langchain-core` 1.8.4 vs 1.8.5); each agent reads the sibling's `.env` (`daq1/agent.py` L73, `daq2/agent.py` L74). | Phase 2 |
| **Medium** | `daq2/server.py` (979 LOC) & `daq1/server.py` (665 LOC) + agent duplication | Monolithic server files increase merge conflicts as tools grow; ~120 lines of CLI/REPL/history code are duplicated between `daq1/agent.py` and `daq2/agent.py`. | Phase 2 |
| **Low** | `daq1/webis.py` (L22, L65–72) & `daq2/pbeast.py` (L244–257) | `webis.object_url` drops the offending `obj` string via `_seg("", "object")`; `WEBIS_URL` is frozen at import time; `pbeast.series_id` does not reject whitespace in `obj`. | Phase 1 |
| **Low** | Dead code & missing tests | Unused `tdaq.SERVICE_PARTITIONS` (`tdaq.py` L18), unused `"conclusion"` fallback (`servers.py` L98), unused `timeutil.to_seconds_ceil()` (`timeutil.py` L135), 4 unused `ErrorCode` literals (`not_recorded`, `not_archived_yet`, `unknown_metric`, `no_active_channels` in `daq2/errors.py`), duplicate `MAX_LIST`/`MAX_LISTED` (`daq2/server.py` L26–27), stale `_META_KEYS` (`rule`, `trigger_tool_url`, `description`, `url` in `grounding.py` L20–23), and **0 tests** for `common/tdaq_common/bridge.py`. | Phase 1 |

---

## 2. Target 6-Layer Production Architecture

The platform is organized into **six strict layers**, synthesizing the codebase lessons, the three WP1 service studies ([RC/PMG](wp1/WP1-RunControl-ProcessManagement.md), [IS](wp1/WP1-InformationService.md), [ERS](wp1/WP1-ErrorReportingSystem.md)), and the WP2 architectural review ([WP2 Literature Review](wp2/WP2-LiteratureReview-AgenticArchitectures.md)).

```mermaid
flowchart TB
    subgraph L1["Layer 1: Operator & Developer Interfaces"]
        CLI["Shared Dev CLI (Phase 2)\ntdaq-is-live / tdaq-is-archive (--history, /history, -v)"]
        WEB["Web Shifter UI (Deferred Phase 3)\nReact/TS · Transparency Drawer · Clickable Chips"]
    end

    subgraph L2["Layer 2: Agent Runtime & Guardrails (packages/tdaq-runtime [agent])"]
        ORCH["Unified Gateway & Router (Deferred Phase 3)\nFastAPI + CERN OIDC · Routes <=15 tools/turn\nCross-Service Disagreement Detector"]
        LOOP["Answer Loop & Guardrails (Phase 1-2)\nInput Gates (paste, TZ) · Freshness Guard\nRetries (5xx / malformed) · Grounding v2"]
        BRIDGE["MCP Client Bridge (Phase 1-2)\nstdio or Streamable HTTP · Optional <svc>__ Prefix · Trace"]
    end

    subgraph L3["Layer 3: Independent Stateless MCP Servers (1 Package per Team)"]
        S1["services/is_live (Phase 2)\nTier 3: Live IS via Webis"]
        S2["services/is_archive (Phase 2)\nTier 2: Archived IS via P-BEAST"]
        S3["services/pmg (Deferred Phase 3)\nTier 2/3: OS Process State"]
        S4["services/config_oks (Deferred Phase 3)\nTier 1: OKS MCP Resources"]
        S5["services/ers (Deferred Phase 3)\nTier 2/3: Error Issues (Volume Control)"]
    end

    subgraph L4["Layer 4: Shared Server Core (packages/tdaq-runtime/core — ZERO LLM Deps)"]
        CORE["@read_only_tool (EffectClass, 64KB cap, audit log)\nparallel_map (-v query capture) · Validation · Normalization · CERN/UTC Formatting"]
    end

    subgraph L5["Layer 5: Semantic & Response Contracts (packages/tdaq-contracts — ZERO I/O)"]
        CONTRACTS["ProvenanceEnvelope (available, vocabulary, tier, time, caveats, not_answered)\nWP2 Vocabulary Registry (rc.fsm, rc.supervision, pmg.process, ers.issue, is.generic, oks.config)\nCI Collision Test · 4-Value EffectClass (read / read-heavy / subscribe / mutate)"]
    end

    subgraph L6["Layer 6: Read-Only ATLAS TDAQ Backends & Open-Weights Inference"]
        WEBIS["Webis (HTTP GET)\nLive IS (and future OKS/ERS REST/SSE)"]
        PBEAST["P-BEAST (HTTPS GET)\nArchived IS (CERN CA Bundle)"]
        OTHER["OKS / Splunk / MTS (Deferred Phase 3)"]
        AIGW["CERN AI Gateway\ngpt-oss-20b · qwen3.8-27b-fp16"]
    end

    CLI --> LOOP
    WEB -.-> ORCH -.-> LOOP
    LOOP <-->|"HTTPS (AIGW_API_KEY)"| AIGW
    LOOP --> BRIDGE
    BRIDGE -->|"MCP stdio / Streamable HTTP"| S1 & S2
    BRIDGE -.->|"MCP Streamable HTTP (Phase 3)"| S3 & S4 & S5
    S1 & S2 --> CORE --> CONTRACTS
    S3 & S4 & S5 -.-> CORE
    S1 --> WEBIS
    S2 --> PBEAST
    S3 & S4 & S5 -.-> OTHER
```

### CERN Deliverable → Target Service Naming Map ([ADR-001](adr/ADR-001-semantic-service-naming.md))

| CERN Work Package / Current Path (`testing`) | Target Workspace Path | Target Python Package | Data Tier & Backend |
|---|---|---|---|
| `DAQ-WP2` / `common/` | `packages/tdaq-contracts/` + `packages/tdaq-runtime/` | `tdaq_contracts`, `tdaq_runtime` | Shared contracts, WP2 vocabularies, core tooling, guardrails & CLI |
| `DAQ-WP3` / `daq1/` | `services/is_live/` | `tdaq_is_live` | Tier 3 — Live IS via Webis (`HTTP GET`) |
| `DAQ-WP4` / `daq2/` | `services/is_archive/` | `tdaq_is_archive` | Tier 2 — Archived IS via P-BEAST (`HTTPS GET` + CERN CA) |
| Future `DAQ-WP4` | `services/pmg/` | `tdaq_pmg` | Tier 2/3 — Process Management (`pmg.process`) |
| Future `DAQ-WP4` | `services/config_oks/` | `tdaq_config_oks` | Tier 1 — Static Configuration / OKS (MCP Resources + read tools) |
| Future `DAQ-WP4` | `services/ers/` | `tdaq_ers` | Tier 2/3 — Error Reporting System (Splunk archive / MTS via `webis_server`) |

---

## 3. Target Repository Structure & Complete Migration Map

Only active packages exist in the repository — **no empty placeholder directories** are created for deferred Phase 3 services or UI apps.

```text
atlas-agent/
├── pyproject.toml
├── uv.lock
├── .env.example
├── CODEOWNERS
├── README.md
├── .github/workflows/
│   ├── ci-contracts.yml
│   ├── ci-runtime.yml
│   ├── ci-is-live.yml
│   └── ci-is-archive.yml
│
├── packages/
│   ├── tdaq-contracts/
│   │   ├── pyproject.toml
│   │   ├── src/tdaq_contracts/
│   │   │   ├── __init__.py
│   │   │   ├── effects.py
│   │   │   ├── vocabularies.py
│   │   │   └── provenance.py
│   │   └── tests/
│   │       ├── test_collision.py
│   │       ├── test_effects.py
│   │       └── test_provenance.py
│   │
│   └── tdaq-runtime/
│       ├── pyproject.toml
│       ├── src/tdaq_runtime/
│       │   ├── __init__.py
│       │   ├── core/
│       │   │   ├── __init__.py
│       │   │   ├── tooling.py
│       │   │   ├── validation.py
│       │   │   ├── normalization.py
│       │   │   ├── formatting.py
│       │   │   └── config.py
│       │   ├── guardrails/
│       │   │   ├── __init__.py
│       │   │   ├── input_gates.py
│       │   │   ├── freshness.py
│       │   │   └── grounding.py
│       │   └── agent/
│       │       ├── __init__.py
│       │       ├── bridge.py
│       │       ├── loop.py
│       │       ├── cli.py
│       │       ├── keys.py
│       │       └── trace.py
│       └── tests/
│           ├── test_tooling.py
│           ├── test_validation.py
│           ├── test_normalization.py
│           ├── test_formatting.py
│           ├── test_input_gates.py
│           ├── test_freshness.py
│           ├── test_grounding.py
│           ├── test_bridge.py
│           ├── test_loop.py
│           ├── test_keys.py
│           └── test_trace.py
│
├── services/
│   ├── is_live/                       # formerly daq1/
│   │   ├── pyproject.toml
│   │   ├── README.md
│   │   ├── src/tdaq_is_live/
│   │   │   ├── __init__.py
│   │   │   ├── config.py
│   │   │   ├── webis.py
│   │   │   ├── aliases.py
│   │   │   ├── validation.py
│   │   │   ├── tools/
│   │   │   │   ├── __init__.py
│   │   │   │   ├── discovery.py
│   │   │   │   ├── run_control.py
│   │   │   │   └── counters.py
│   │   │   ├── server.py
│   │   │   ├── prompt.py
│   │   │   └── agent.py
│   │   └── tests/
│   │       ├── conftest.py
│   │       ├── test_webis.py
│   │       ├── test_validation.py
│   │       ├── test_tools.py
│   │       └── test_agent.py
│   │
│   └── is_archive/                    # formerly daq2/
│       ├── pyproject.toml
│       ├── README.md
│       ├── certs/cern-ca.pem
│       ├── src/tdaq_is_archive/
│       │   ├── __init__.py
│       │   ├── config.py
│       │   ├── errors.py
│       │   ├── pbeast.py
│       │   ├── timeutil.py
│       │   ├── validation.py
│       │   ├── catalog.py
│       │   ├── series.py
│       │   ├── tools/
│       │   │   ├── __init__.py
│       │   │   ├── discovery.py
│       │   │   ├── run_control.py
│       │   │   └── metrics.py
│       │   ├── server.py
│       │   ├── prompt.py
│       │   └── agent.py
│       └── tests/
│           ├── conftest.py
│           ├── test_pbeast.py
│           ├── test_timeutil.py
│           ├── test_series.py
│           ├── test_validation.py
│           ├── test_tools.py
│           └── test_agent.py
│
├── evals/
│   ├── README.md
│   ├── datasets/v1/
│   │   ├── common/
│   │   │   ├── guardrails.yaml
│   │   │   └── grounding.yaml
│   │   ├── is_live/
│   │   │   ├── single_turn.yaml
│   │   │   └── multi_turn.yaml
│   │   └── is_archive/
│   │       ├── single_turn.yaml
│   │       └── multi_turn.yaml
│   ├── fixtures/
│   │   ├── is_live/
│   │   └── is_archive/
│   ├── runners/
│   │   ├── offline.py
│   │   └── live.py
│   └── results/
│
└── docs/
    ├── ARCHITECTURE.md
    ├── PRODUCTION_ARCHITECTURE.md
    ├── ADDING_A_SERVICE.md
    ├── BENCHMARKING.md
    ├── ASSUMPTIONS_FOR_SUPERVISOR.md
    ├── adr/
    ├── wp1/
    └── wp2/
```

### Directory & Module Responsibilities

<details>
<summary><strong>Root &amp; CI Workflows</strong></summary>

| Path | Responsibility |
|---|---|
| `pyproject.toml` | `uv` workspace root + `ruff` + `mypy` + `import-linter` |
| `uv.lock` | Single unified lockfile across all workspace packages |
| `.env.example` | Documented env vars (`AIGW_API_KEY`, `WEBIS_URL`, `PBEAST_URL`) |
| `CODEOWNERS` | Per-package ownership (`@platform`, `@is-live`, `@is-archive`) |
| `README.md` | Project overview + CERN deliverable naming map |
| `.github/workflows/ci-contracts.yml` | Triggers on `packages/tdaq-contracts/**` → full offline suite |
| `.github/workflows/ci-runtime.yml` | Triggers on `packages/tdaq-runtime/**` → full offline suite |
| `.github/workflows/ci-is-live.yml` | Path-scoped: `services/is_live/**` (~20s) |
| `.github/workflows/ci-is-archive.yml` | Path-scoped: `services/is_archive/**` (~20s) |

</details>

<details>
<summary><strong><code>packages/tdaq-contracts/</code></strong> — Pure schemas &amp; WP2 semantic layer</summary>

Deps: `pydantic`, `tzdata` **ONLY**.

| Path | Responsibility |
|---|---|
| `effects.py` | `EffectClass`: `read \| read-heavy \| subscribe \| mutate` |
| `vocabularies.py` | `VocabularyId`, `StateToken`, 3 RC/PMG + ERS/IS/OKS vocabularies |
| `provenance.py` | `Instant`, `Caveat`, `UnansweredItem`, `ProvenanceEnvelope` (v1.0) |
| `tests/test_collision.py` | WP2 CI Collision Test (hard build gate) |

</details>

<details>
<summary><strong><code>packages/tdaq-runtime/</code></strong> — Shared server core + optional <code>[agent]</code> runtime</summary>

- **Base deps:** `tdaq-contracts` ONLY (NO LLM, NO `fastmcp`, NO `readline`).
- **Extra `[agent]`:** `fastmcp`, `langchain`, `langchain-openai`, `langgraph`, `openai`.

| Path | Responsibility |
|---|---|
| `core/tooling.py` | `@read_only_tool(effect=...)`, 64KB cap, `parallel_map`, `_debug_queries`, audit log |
| `core/validation.py` | Placeholder checks, case-insensitive list matching |
| `core/normalization.py` | Unicode cleanup, possessive strip, Levenshtein `<= 2` typo suggestions |
| `core/formatting.py` | Dual-zone CERN/UTC `describe()`, `sanitize_text()` |
| `core/config.py` | Lazy env helpers, URL scheme validation & userinfo redaction |
| `guardrails/input_gates.py` | `[agent]` Pasted-table detector + pluggable service pre-checks (`is_archive` TZ) |
| `guardrails/freshness.py` | `[agent]` Expanded telemetry-claim detector + `[Live snapshot]` history tagging |
| `guardrails/grounding.py` | `[agent]` Typed Grounding v2 (exact IDs, bounded tol, states/booleans, archive history) |
| `agent/bridge.py` | `[agent]` FastMCP `Client` → `StructuredTool` (+ optional `<svc>__` prefix) |
| `agent/loop.py` | `[agent]` Answer loop (fixed 5xx/slice offset, `_retry_messages`, `VerboseLLMCallback`) |
| `agent/cli.py` | `[agent]` Shared CLI flags, REPL, history window, readline/paste input |
| `agent/keys.py` | `[agent]` `AIGW_API_KEY` loader (env → repo root `.env` → service `.env`) |
| `agent/trace.py` | `[agent]` Context-var JSONL execution trace (`TDAQ_TRACE`) |
| `tests/test_bridge.py` | NEW (previously 0 tests) |

</details>

<details>
<summary><strong><code>services/is_live/</code></strong> — Formerly <code>daq1/</code> (DAQ-WP3, Live IS via Webis, Tier 3)</summary>

- **Base deps:** `tdaq-contracts`, `tdaq-runtime`, `fastmcp`, `httpx` (NO LLM).
- **Extra `[cli]`:** `tdaq-runtime[agent]`.

| Path | Responsibility |
|---|---|
| `config.py` | Lazy `WEBIS_URL`, `WEBIS_TZ`, `WEBIS_TIMEOUT`, `ROOT_CONTROLLER` |
| `webis.py` | Read-only Webis HTTP GET client (lazy URL, fixed `object_url`) |
| `aliases.py` | Live IS shorthand (`RunCntrl`/`RC` → `RunCtrl`, `LB` → `LumiBlock`) |
| `validation.py` | Strict `available=False` + typo suggestions + optional TTL cache (A6) |
| `tools/discovery.py` | `list_partitions`, `list_is_servers`, `list_is_objects`, `read_is_object` |
| `tools/run_control.py` | `get_run_state`, `get_controllers`, `get_run_info`, `get_run_timing`, `get_partition_overview` |
| `tools/counters.py` | `get_event_counters` |
| `server.py` | Thin FastMCP entrypoint (`--transport stdio\|http`, `--profile`) |
| `prompt.py` | IS-Live prompt + scoped vocabulary |
| `agent.py` | Thin CLI entrypoint (~40 LOC) → `tdaq_runtime.agent.cli` |
| `tests/conftest.py` | No `sys.path.insert` needed |

</details>

<details>
<summary><strong><code>services/is_archive/</code></strong> — Formerly <code>daq2/</code> (DAQ-WP4, Archived IS via P-BEAST, Tier 2)</summary>

- **Base deps:** `tdaq-contracts`, `tdaq-runtime`, `fastmcp`, `httpx` (NO LLM).
- **Extra `[cli]`:** `tdaq-runtime[agent]`.

| Path | Responsibility |
|---|---|
| `config.py` | Lazy `PBEAST_URL`, `PBEAST_CA_BUNDLE`, `ROOT_CONTROLLER` |
| `errors.py` | Pruned `ErrorCode` Literal + `PBeastError` |
| `pbeast.py` | Read-only P-BEAST HTTPS GET client (+ whitespace check in `series_id`) |
| `timeutil.py` | Strict ISO/TZ/DST/2h-window parser |
| `validation.py` | 300s cached partition & class validation |
| `catalog.py` | Verified P-BEAST named series, rates, LHC conditions |
| `series.py` | Pure P-BEAST segment/transition/duration/statistics math |
| `tools/discovery.py` | `pbeast_health`, `list_partitions`/`classes`/`attributes`/`objects`/`known_series`, `get_series` |
| `tools/run_control.py` | `get_state_at`, `get_state_transitions`, `get_rc_commands`, `get_state_durations`, `get_run_at`, `get_controllers_at` |
| `tools/metrics.py` | `get_counter_change`, `get_rates_at`, `get_rate_statistics`, `get_stream_rates_at`, `get_lhc_at` |
| `server.py` | Thin FastMCP entrypoint (`--transport stdio\|http`, `--profile`) |
| `prompt.py` | IS-Archive prompt + scoped vocabulary |
| `agent.py` | Thin CLI entrypoint (~40 LOC) + missing-timezone pre-check hook |
| `tests/conftest.py` | No `sys.path.insert` needed |

</details>

<details>
<summary><strong><code>evals/</code> &amp; <code>docs/</code></strong> — Evaluations and documentation</summary>

| Path | Responsibility |
|---|---|
| `evals/datasets/v1/common/guardrails.yaml` | Table pastes, freshness phrases, negative controls (`"Start time..."`) |
| `evals/datasets/v1/common/grounding.yaml` | Synthetic (`tool_json`, `corrupted_answer`, `expected_flags`) |
| `evals/datasets/v1/is_live/single_turn.yaml` | Reliability, typos, aliases, strict `available=False`, dynamic oracle checks |
| `evals/datasets/v1/is_live/multi_turn.yaml` | Live freshness (`"Is it still running?"`), follow-ups, history on/off |
| `evals/datasets/v1/is_archive/single_turn.yaml` | Exact expected archive facts, missing TZ, `>100` ctls, 2h cap |
| `evals/datasets/v1/is_archive/multi_turn.yaml` | Clarification carry-over (`"CERN time"`), topic pivots, history on/off |
| `evals/fixtures/` | Strictly synthetic/redacted JSONs (safe to commit per `.gitignore`) |
| `evals/runners/offline.py` | PR CI runner (0 network, 0 LLM cost, `<10s`) |
| `evals/runners/live.py` | CERN VPN/SSH benchmark (`pass^k`, correctness, `Coverage@Acc`, RSS → JSON + MD) |
| `evals/results/` | Gitignored raw runs |
| `docs/ARCHITECTURE.md` | Current `testing` baseline (Deliverable 1) |
| `docs/PRODUCTION_ARCHITECTURE.md` | This document (Target Production Blueprint) |
| `docs/ADDING_A_SERVICE.md` | Step-by-step onboarding runbook for `pmg`, `config_oks`, `ers` |
| `docs/BENCHMARKING.md` | Deliverable 2 metrics & historical results |
| `docs/ASSUMPTIONS_FOR_SUPERVISOR.md` | Reconciled A1–A8 + D1–D5 sign-off register |
| `docs/adr/` | ADR-001 through ADR-008 + index |
| `docs/wp1/` | WP1 service studies |
| `docs/wp2/` | WP2 literature review |

</details>

### Complete Old-to-New File Migration Map

| Current Path (`testing`) | Target Path | Action | Concrete Change |
|---|---|---|---|
| `common/tdaq_common/provenance.py` | `packages/tdaq-contracts/src/tdaq_contracts/provenance.py` | **Move + extend** | Add backward-compatible `vocabulary`, `tier`, `caveats`, `not_answered`. |
| *(new)* | `packages/tdaq-contracts/src/tdaq_contracts/{vocabularies,effects}.py` | **Create** | Implement WP2 vocabulary registry + CI collision test + 4-value `EffectClass`. |
| `common/tdaq_common/servers.py` | `packages/tdaq-runtime/src/tdaq_runtime/core/tooling.py` | **Rename + enhance** | Add `effect: EffectClass`, `destructiveHint=False`, `idempotentHint=True`, promoted `parallel_map()`, remove unused `"conclusion"` key (L98). |
| `common/tdaq_common/validation.py` | `core/validation.py`, `core/normalization.py`, `guardrails/input_gates.py`, `agent/cli.py` | **Split (bugfix)** | Removes `import readline` side-effect from MCP server subprocesses (L18–22); isolates pure validation, normalization, table-paste gate, and CLI stdin I/O. |
| `common/tdaq_common/tdaq.py` | `core/formatting.py` + per-service `config.py` | **Split + remove** | Keep `describe()`/`sanitize_text()` in `formatting.py`; delete unused `SERVICE_PARTITIONS` (L18); move `ROOT_CONTROLLER` into service config. |
| `common/tdaq_common/vocabulary.py` | Per-service `prompt.py` | **Dissolve** | Scope vocabulary per service so live IS, P-BEAST, PMG, OKS, and ERS terms never leak across agents. |
| `common/tdaq_common/checks.py` | `agent/loop.py` + `guardrails/freshness.py` | **Split + bugfix** | Fix 5xx `prior` reset + `turn_msgs` slice-offset bug (L141–155), fix `_retry_messages()` orphan `tool_calls` (L102–106), expand telemetry-claim freshness check (L36–42). |
| `common/tdaq_common/grounding.py` | `guardrails/grounding.py` | **Rewrite (typed)** | Parse typed facts directly from tool JSON (exact IDs, bounded tolerance, states/booleans, strip `detail`/`header`/`summary`/`*_note`, archive-only cross-turn grounding). |
| `common/tdaq_common/{bridge,keys,trace}.py` | `agent/{bridge,keys,trace}.py` | **Keep intact** | Add optional `tool_prefix` to `bridge.py` + new `test_bridge.py`; stop passing sibling `.env` paths to `keys.load_key`. |
| `daq1/webis.py` | `services/is_live/src/tdaq_is_live/webis.py` | **Keep + minor fix** | Lazy `WEBIS_URL` lookup (L22); pass offending `obj` to `_seg(obj, "object")` (L70). |
| `daq1/validation.py` | `services/is_live/src/tdaq_is_live/validation.py` | **Refactor** | Enforce strict `available=False` for absent partitions ([ADR-002](adr/ADR-002-strict-unknown-partitions.md)) + `possible_typo` (`<= 2` edit distance) + optional TTL cache (A6). |
| `daq1/server.py` (665 LOC) | `services/is_live/src/tdaq_is_live/{server.py,tools/*}` | **Split + fix** | Use `tooling.parallel_map()` (fixes dropped `-v` Webis queries at L200–201, L448–449); remove `_not_in_is` `available=True`; attach `vocabulary`/`tier`/`not_answered`; add `--transport stdio\|http`. |
| `daq2/{pbeast,timeutil,series,catalog}.py` | `services/is_archive/src/tdaq_is_archive/{...}.py` | **Keep intact + tiny fixes** | Reject whitespace in `pbeast.series_id()` (L253–256); remove or wire unused `timeutil.to_seconds_ceil()` (L135); prune 4 unused `ErrorCode` literals in `errors.py`. |
| `daq2/server.py` (979 LOC) | `services/is_archive/src/tdaq_is_archive/{server.py,tools/*}` | **Split** | Split into `tools/{discovery,run_control,metrics}.py` + thin `server.py`; remove duplicate `MAX_LIST`/`MAX_LISTED` (L26–27); attach `vocabulary`/`tier`/`caveats`; add `--transport stdio\|http`. |
| `daq1/agent.py` + `daq2/agent.py` | `agent/cli.py` + thin `agent.py` (~40 LOC each) | **Deduplicate** | Shared CLI, `/history`, `TDAQ_HISTORY`; filter `[Unverified]`/`[Check:]` out of history; stamp `is_live` snapshots; wire `is_archive` missing-timezone pre-check. |
| `benchmarks/*` | `evals/*` | **Upgrade** | Versioned `datasets/v1/`, synthetic `fixtures/`, offline CI runner + live multi-turn benchmark (JSON + Markdown, combined RSS). |

---

## 4. Dependency Governance & CI Enforcement

### 4.1 Dependency DAG

```mermaid
flowchart LR
    C["tdaq-contracts\n(pydantic, tzdata)"]
    RC["tdaq-runtime/core\n(zero LLM, zero fastmcp, zero readline)"]
    RA["tdaq-runtime [agent]\n(guardrails + agent + fastmcp + LLM SDKs)"]
    SL["services/is_live server\n(+ fastmcp, httpx)"]
    SA["services/is_archive server\n(+ fastmcp, httpx)"]
    CLI["Thin CLI entrypoints\n(services/*/agent.py)"]
    EV["evals/ runners"]

    SL --> RC --> C
    SA --> RC
    RA --> RC
    CLI --> RA
    CLI --> SL & SA
    EV --> RA
    EV --> C
```

### 4.2 Automated Build Gates (`pyproject.toml` + GitHub Actions)

1. **`import-linter` contracts (blocking on every PR):**
   - `tdaq_contracts` cannot import `tdaq_runtime` or any `tdaq_*` service package.
   - `tdaq_runtime.core` cannot import `tdaq_runtime.guardrails`, `tdaq_runtime.agent`, `fastmcp`, `langchain*`, `langgraph`, `openai`, or `readline`.
   - `tdaq_is_live` and `tdaq_is_archive` cannot import each other.
   - Server/tool modules (`server.py`, `tools/*`, `webis.py`, `pbeast.py`) cannot import `tdaq_runtime.agent`, `tdaq_runtime.guardrails`, or any LLM SDK.
2. **WP2 Protocol-Surface CI Probes ([WP2 Principle 7](wp2/WP2-LiteratureReview-AgenticArchitectures.md#L182)):**
   - Every service test suite verifies that every registered MCP tool carries `readOnlyHint=True`, `destructiveHint=False`, `idempotentHint=True`, and an `EffectClass` in `{"read", "read-heavy"}`, and that importing `server.py` leaves `langchain`, `langgraph`, and `openai` absent from `sys.modules`.
   - `packages/tdaq-contracts/tests/test_collision.py` verifies every pair of vocabularies has zero unmapped colliding state tokens ([ADR-004](adr/ADR-004-vocabulary-registry-and-collision-test.md)).
3. **Path-scoped PR workflows:**
   - `ci-is-live.yml` (`services/is_live/**`) and `ci-is-archive.yml` (`services/is_archive/**`) each run `ruff`, `mypy`, `lint-imports`, service unit tests, and `evals/runners/offline.py --scope <svc>` in `<30 s` without being blocked by sibling teams.
   - `ci-contracts.yml` and `ci-runtime.yml` run the full offline matrix across all workspace packages.

---

## 5. Contracts, Safety Model & Grounding v2

### 5.1 `ProvenanceEnvelope` (`tdaq_contracts.provenance`)

Backward-compatible with current tool dictionaries while adding first-class WP2 semantic and abstention fields:

```json
{
  "schema_version": "1.0",
  "available": true,
  "tier": 3,
  "vocabulary": "rc.fsm",
  "partition": "ATLAS",
  "controller": "RootController",
  "state": "RUNNING",
  "mode": "Physics",
  "fault": false,
  "busy": false,
  "transition_time": 2177,
  "transition_time_unit": "ms",
  "transition_time_seconds": 2.177,
  "time": { "cern_local": "2026-12-19 10:00:00 CET", "utc": "2026-12-19 09:00:00 UTC" },
  "source": "http://127.0.0.1:8080/info/current/ATLAS/is/RunCtrl/RunCtrl.RootController",
  "caveats": [],
  "not_answered": [
    {
      "question": "command_sender",
      "why": "IS RCStateInfo does not record sender identity; check Run Control logs, ERS, or Access Manager."
    }
  ]
}
```

- **`available=False` invariant ([ADR-002](adr/ADR-002-strict-unknown-partitions.md)):** Always means "no data / validation error / unreachable", paired with machine-readable `reason`, `detail`, and real backend options (`available_partitions`, `suggestions`, `available_servers`, `controller_names`). Never inferred as `"not running"`.
- **20B presentation fields (`header` / `summary`):** Kept until an A/B benchmark on `gpt-oss-20b` proves equal accuracy without them, while explicitly stripped from Grounding v2 numeric sources.

### 5.2 Layered Safety Model (No Pre-LLM Intent Regexes — [ADR-006](adr/ADR-006-structural-guardrails-no-intent-regex.md))

Safety is enforced structurally at the data and verification boundaries — never by pre-LLM control-verb or greeting word lists (removed in commits `1cec23d` and `0ee96a2`):
1. **Transport safety:** `GET`-only HTTP clients (`follow_redirects=False` to block SSRF / CERN SSO HTML login redirects), bundled CERN CA verification for P-BEAST, URL userinfo redaction, path/series character hygiene.
2. **Effect safety ([ADR-005](adr/ADR-005-four-value-effect-taxonomy.md)):** `@read_only_tool(effect=...)` permits only `read` and bounded `read-heavy`; `subscribe` and `mutate` raise at registration time in read-only builds.
3. **Context safety:** 64 KB serialized byte cap + string/list/dict truncation in `core/tooling.py`; mandatory narrowing and controller caps (`100` in `is_live`/`is_archive`, `2h` archive window cap).
4. **Live-freshness safety (`guardrails/freshness.py`):** Expanded `_TELEMETRY_CLAIM` covering `"still running"`, `"remains"`, contractions (`"it's running"`), all 6 STOP drain states (`ROIBSTOPPED`..`GTHSTOPPED`), `ABSENT`, `fault=true/false`, `busy=true/false`, lumiblocks, and event counts; `[Live snapshot ...]` tags on saved `is_live` history; excluding `[No answer]`/`[Unverified]`/`[Check:]` from history.
5. **Typed Grounding v2 (`guardrails/grounding.py`):**
   - Extracts typed facts directly from parsed tool JSON instead of flat regex scraping over dumped JSON.
   - **Strips non-telemetry prose keys:** `detail`, `header`, `summary`, `note`, `*_note`, `source`, `series`, `descriptions`, `warning`, `cause`, `is_updated_tz` (pruning dead `_META_KEYS`).
   - **Exact-match ID protection:** `run_number`, `RunNumber`, `lumiblock`, `LumiBlockNumber` (and future PIDs) never undergo `SCALES` multiplication (fixes `512345` matching `"Run 512"`).
   - **Bounded rounding tolerance:** Replaces trailing-zero explosion (`0.5 * 10**zeros`) with bounded rounding tolerance (`<= 1%` relative for rounded integers `>= 100`, `±0.5` for smaller integers), catching `"1000 Hz"` against `1400`.
   - **State & boolean verification:** Flags answers asserting an FSM/process state or `fault`/`busy`/`recording_enabled` boolean absent from tool outputs.
   - **Archive vs. live cross-turn scoping:** Prior-turn tool outputs are valid grounding sources for `is_archive` (immutable archive) when `history=on`, and **forbidden** for `is_live` telemetry (reinforcing live freshness).

---

## 6. Multi-Turn Follow-Up & Clarification Architecture

### 6.1 Where Follow-Up and Clarification Live

| Capability | Files Responsible | Design Role |
|---|---|---|
| **Conversation memory & hygiene** | `tdaq_runtime/agent/cli.py`, `tdaq_runtime/agent/loop.py` | Holds bounded rolling dialogue window (6 turns) + per-session archive tool-output ring buffer; preserves `prior` across 5xx retries; excludes `[No answer]`/`[Unverified]`/`[Check:]`; stamps `is_live` turns as stale snapshots. |
| **Live follow-up freshness** | `tdaq_runtime/guardrails/freshness.py` | Forces a fresh MCP tool call if a 20B model tries to answer a live follow-up (*"Is it still running?"*) from Turn-1 memory. |
| **Pre-LLM hard clarifications** | `tdaq_runtime/guardrails/input_gates.py` | `0` LLM calls for: (a) pasted table/log → *"What would you like me to check?"*; (b) `is_archive` bare clock time (`08:00`) with no timezone in the turn or last 2 turns of history → *"CERN local time or UTC?"*. **Saved into `history`** so Turn 2 `"CERN time"` executes cleanly. |
| **Deterministic validation & typo suggestions** | `tdaq_runtime/core/{validation,normalization}.py`, `services/*/validation.py`, `services/is_archive/timeutil.py` | Returns structured `available=False` + `reason` + real backend options (`available_partitions`, `suggestions`, `available_servers`, `controller_names`, DST/2h conflict details). |
| **Prompt-level clarifications** | `services/*/prompt.py` | Instructs the model to ask directly (0 tool calls) when a partition is missing or a question is underspecified, and to carry over entities when `--history on`. |

### 6.2 The 3-Stage Clarification Funnel

```mermaid
flowchart TD
    Q["User Question + History"] --> S1{"Stage 1: Input Gate (Code)\nPasted table? Bare clock time w/o TZ?"}
    S1 -->|Yes| R1["Ask exact fixed question\n(0 LLM calls; saved to history)"]
    S1 -->|No| S2{"Stage 2: LLM + Prompt Rules\nMissing partition or vague request?"}
    S2 -->|Yes| R2["LLM asks directly (0 tool calls)\ne.g. 'Which partition?'"]
    S2 -->|No| CALL["LLM calls MCP Tool"]
    CALL --> S3{"Stage 3: Tool Validation (Code)\nTypo / missing server / DST / >100 ctls?"}
    S3 -->|Yes| R3["Tool returns available=False +\nreason + real backend options\n-> LLM asks using ONLY those options"]
    S3 -->|No| OK["Tool returns ProvenanceEnvelope -> Grounding v2 -> Answer"]
```

### 6.3 End-to-End Follow-Up & Clarification Sequence

```mermaid
sequenceDiagram
    actor Op as Operator (CLI / Future UI)
    participant Loop as Agent Loop & Guardrails
    participant LLM as CERN AI Gateway (20B Model)
    participant Bridge as MCP Bridge
    participant MCP as is_live MCP Server
    participant Webis as Webis (Live IS)

    Op->>Loop: "Is ATLASs running?"
    Loop->>Loop: Input Gate (pass)
    Loop->>LLM: System prompt + live partition list + question
    LLM->>Bridge: get_run_state(partition="ATLASs")
    Bridge->>MCP: MCP tools/call
    MCP->>Webis: GET /info/current?format=json
    Webis-->>MCP: ["ATLAS", "initial", ...]
    MCP->>MCP: Normalization: edit_distance("ATLASs", "ATLAS") == 1
    MCP-->>Bridge: available=False, reason="possible_typo", suggestions=["ATLAS"]
    Bridge-->>LLM: Tool JSON (_debug_queries printed in -v & stripped)
    LLM-->>Loop: "Did you mean partition ATLAS?"
    Loop->>Loop: Save clarification exchange to history
    Loop-->>Op: "Did you mean partition ATLAS?"

    Op->>Loop: "Yes, ATLAS"
    Loop->>LLM: History + "Yes, ATLAS"
    LLM->>Bridge: get_run_state(partition="ATLAS")
    Bridge->>MCP: MCP tools/call
    MCP->>Webis: GET /info/current/ATLAS/is/RunCtrl/RunCtrl.RootController
    Webis-->>MCP: state=RUNNING, transitionTime=2177 (ms), fault=false
    MCP-->>Bridge: ProvenanceEnvelope (available=True, vocabulary="rc.fsm", tier=3)
    Bridge-->>LLM: Tool JSON
    LLM-->>Loop: "ATLAS is running in Physics mode (transition: 2.177 s, no faults)."
    Loop->>Loop: Grounding v2 verifies RUNNING, 2.177 s, fault=false
    Loop->>Loop: Save reply stamped [Live snapshot at HH:MM:SS CET]
    Loop-->>Op: Verified answer (+ -v trace)

    Op->>Loop: "Is it still running?"
    Loop->>LLM: History (with staleness stamp) + "Is it still running?"
    Note over Loop,LLM: If LLM answers from history without calling a tool, freshness.py catches "still running" and forces a fresh Webis call.
```

> **Why no heavy state-machine `ClarificationEngine` right now:** Structured tool errors (`available=False` + real options) combined with `history=on` and the targeted `is_archive` timezone pre-check already handle missing slots, typos, and topic pivots without brittle reply-classifier heuristics (`Direct`/`Partial`/`Pivot`) or dual-memory drift. When a Phase 3 Web UI requires clickable chips, a thin FastAPI adapter translates the exact same `reason` + `available_*` / `suggestions` fields into UI chips with zero MCP server changes.

---

## 7. Two-Tier Evaluation Architecture (`evals/`)

Aligned with [WP2 §10](wp2/WP2-LiteratureReview-AgenticArchitectures.md#L428-L448) and [ADR-008](adr/ADR-008-two-tier-evaluation-architecture.md):

```mermaid
flowchart LR
    subgraph PR["Tier 1: Offline PR CI (GitHub Actions, 0 LLM cost, <10s)"]
        FIX["Synthetic/Redacted Fixtures\n(no real CERN hostnames)"] --> OFF["evals/runners/offline.py"]
        DS1["guardrails.yaml\ngrounding.yaml\ntest_collision.py"] --> OFF
        OFF --> GATE["Blocking PR Gate"]
    end

    subgraph LIVE["Tier 2: Live Benchmark (CERN VPN + Webis SSH)"]
        DS2["datasets/v1/*/single_turn.yaml\ndatasets/v1/*/multi_turn.yaml"] --> RUN["evals/runners/live.py"]
        RUN -->|"3 repeats, temp=0, seed=0"| GW["gpt-oss-20b & qwen3.8-27b-fp16"]
        GW --> REP["JSON + Markdown Report\nCorrectness · pass^k · Coverage@Acc\nLatency (p50/p95) · Agent+Server RSS"]
    end
```

- **Live vs. Archive golden rules:**
  - `is_archive` (immutable past) asserts exact archived facts (e.g., `"not running at 08:00"`, `"entered RUNNING at 08:16:28 CEST"`).
  - `is_live` (live changing state) asserts exact values against synthetic `evals/fixtures/is_live/` in Tier 1, and uses **dynamic oracle checks** in Tier 2 (verifying the model's answer matches the live Webis/tool payload from that run, with expected tools and zero `[Check:]` flags).
- **Confidentiality compliance:** Real CERN recordings (`daq1/bench/cassettes/`, `daq2/bench/fixtures/`, `evals/results/`) remain gitignored per [`.gitignore`](../.gitignore#L42-L57). Only synthetic/redacted fixtures are committed under `evals/fixtures/`.

---

## 8. Phased Implementation Roadmap (Now vs. Explicitly Deferred)

| Phase | Scope | Exit Criteria |
|---|---|---|
| **Phase 1 — Bugfixes & Contracts** *(Implement Now)* | 1. Create `packages/tdaq-contracts` (`ProvenanceEnvelope`, WP2 vocabularies + CI collision test, 4-value `EffectClass`).<br>2. Fix all Section 1.2 runtime bugs: 5xx `prior` reset + `turn_msgs` slice offset, `_retry_messages` orphan `tool_calls`, expanded freshness check, exclude `[Unverified]`/`[Check:]` from history, `parallel_map` in `is_live`, `object_url` + lazy `WEBIS_URL`, `series_id` whitespace, strict `available=False` + typo guard ([ADR-002](adr/ADR-002-strict-unknown-partitions.md)), `is_archive` missing-timezone pre-check.<br>3. Rewrite `grounding.py` (typed Grounding v2).<br>4. Add `test_bridge.py` + regression tests for every bug above; prune dead code. | 100% pass on all existing + new offline tests; zero false `"not running"` on `"ATLASs"`/`"4"`; Grounding v2 catches `1000` vs `1400`, `Run 512` vs `512345`, `detail` leaks, and flipped FSM states; collision test passes; `gpt-oss-20b` missing-timezone passes 3/3. |
| **Phase 2 — Workspace Restructure, CI & Evals** *(Implement Now)* | 1. Migrate to `uv` workspace (`tdaq-contracts`, `tdaq-runtime`, `services/is_live`, `services/is_archive`), single `uv.lock`, remove `sys.path.insert` and cross-`.env` reads.<br>2. Split `validation.py` (`readline` side-effect fix), split `is_live`/`is_archive` tools into `tools/`, deduplicate CLI into `tdaq_runtime.agent.cli`, add `--transport stdio\|http`.<br>3. Enable `ruff`, `mypy`, `import-linter`, protocol-surface CI probes, `CODEOWNERS`, and path-scoped GitHub Actions.<br>4. Build `evals/` (`datasets/v1/`, synthetic `fixtures/`, `offline.py`, `live.py` with JSON + Markdown, multi-turn, combined RSS).<br>5. Apply supervisor-approved items (A1–A8, D1–D5) as confirmed. | Pure MCP servers install zero LLM deps (`langchain*`/`langgraph`/`openai` absent); `lint-imports` enforces 100% isolation; path-scoped PR CI runs in `<30 s` including offline evals; live single + multi-turn benchmarks pass on `gpt-oss-20b` and `qwen3.8-27b-fp16`. |
| **Phase 3 — Deferred Extensions** *(Do NOT Start Until Triggered)* | - **New Services (`pmg`, `config_oks`, `ers`):** Trigger = team assigned + read-only backend credentials + verified schema (follow [ADDING_A_SERVICE.md](ADDING_A_SERVICE.md)).<br>- **Unified Orchestrator, Router & Disagreement Detector:** Trigger = 3rd MCP service active OR supervisor requests single-chat cross-service queries (`apps/orchestrator/`, mounting `<= 15` tools/turn with `<svc>__` prefixing via `bridge.py`).<br>- **Web UI + FastAPI + CERN OIDC + Clickable Clarification Chips:** Trigger = approved shifter web deployment & CERN OKD/SSO target (`apps/api/`, `apps/web/`). | Clean additive drop-in with zero changes to `tdaq-contracts` or existing `is_live`/`is_archive` server internals. |
