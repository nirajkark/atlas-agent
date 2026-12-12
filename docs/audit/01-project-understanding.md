# 01 — Project Understanding Document

> **Repository:** `atlas-agent` (`/home/suyash/codes/atlas-agent`)  
> **Audited Commit:** `8d27b4f` on branch `suyash`  
> **Scope Note:** DevOps / containerization / CI-CD deployment engineering is explicitly deferred per user instruction.

---

## 1. Executive Purpose

`atlas-agent` is a read-only Model Context Protocol (MCP) and LangGraph AI-assistant suite built for CERN **ATLAS Trigger and Data Acquisition (TDAQ)** shifters and experts (WP1–WP4, Nepal/IOE External Participant contribution). Its mission is to let operators ask natural-language questions about:

1. **Live ATLAS TDAQ state (`daq1/`)** — querying the CERN **Information Service (IS)** over the local **Webis** HTTP bridge (`http://127.0.0.1:8080` via SSH tunnel to `vm-onlsw-ai-is.cern.ch`), mirroring all 23 fields of the legacy ATLAS Run Status web page (`ATLAS.html` / `ATLAS.js`) plus generic IS discovery (`list_partitions`, `list_is_servers`, `list_is_objects`, `read_is_object`).
2. **Archived ATLAS TDAQ time-series history (`daq2/`)** — querying CERN's **P-BEAST** archive (`https://vm-atlas-tdaq-cc.cern.ch/tdaq/pbeast/...` with CERN CA TLS verification or offline recorded fixture replay via `PBEAST_REPLAY`), covering Run Control state transitions, data-taking periods, rate anomalies, incident timelines, fault/error reasons, LHC beam modes, trigger/stream rates, ROS panels, and data freshness.

Both assistants share a strict operational invariant: **strictly read-only access** (zero write/control/transition capability against live ATLAS infrastructure) and **grounded, uncertainty-preserving answers** (never fabricate timestamps, states, run numbers, or causal root-cause claims when data is missing, stale, or downsampled).

---

## 2. Repository Structure & Scale

Total verified Python, shell, and HTML source + test code: **8,190 LOC** across three packages (`common/`, `daq1/`, `daq2/`).

| Directory / Package | Role | Key Files | Verified Tests (Offline Baseline) |
| :--- | :--- | :--- | :--- |
| `common/` (`tdaq-common`) | Shared library for MCP stdio bridge, LLM post-answer verification (`checks.py`), numeric/zone grounding (`grounding.py`), FastMCP read-only tool wrapper (`servers.py`), JSONL tracing (`trace.py`), `.env` key loader (`keys.py`), CERN/TDAQ formatting (`tdaq.py`), unused `provenance.py` | 9 source modules, 4 test files (`180` test LOC) | **23 passed** (`uv run pytest ../common/tests`) |
| `daq1/` | Live IS MCP server (12 read-only tools), Webis HTTP client, LangGraph ReAct agent CLI, LLM probe & live eval harnesses, CERN VM test-partition helper | `webis.py`, `server.py` (510 LOC), `agent.py`, `check_llm.py`, `eval_agent.py`, `eval_conversation.py`, `probe_llm.py`, `vm/partition.sh`, 3 test files | **39 passed** (`uv run pytest`) |
| `daq2/` | Archived P-BEAST MCP server (28 read-only tools), HTTP client + CERN CA bundle, strict ISO/DST time parser, time-series interval engine, incident timeline builder, catalog, offline replay store, local simulator, LangGraph agent CLI, Starlette/Uvicorn single-page Web UI, benchmark suite (`bench/` — 329 questions) | `pbeast.py`, `timeutil.py`, `series.py`, `timeline.py`, `catalog.py`, `replay.py`, `sim_pbeast.py`, `server.py` (1,205 LOC), `agent.py`, `ui.py`, `ui.html`, `bench/*.py`, 13 test files | **282 passed** (`uv run pytest`) |
| `docs/` & `plan/` | WP1/WP2 research reports, architecture guide, and multi-stage upgrade/research plans (`plan/analysis.md`, `research-plan.md`, `upgrade-plan.md`) | Markdown, PDF, HTML, DOCX, XLSX | N/A |

**Offline Baseline Total:** **344 passed, 0 failed** (Python `3.14.10`, `uv 0.12.3`; 17 upstream `DeprecationWarning`s from `langsmith/_internal/_beta_decorator.py:92` regarding `asyncio.iscoroutinefunction`).

---

## 3. End-to-End Application Flows

```mermaid
flowchart LR
    User["Shifter / Operator<br/>(CLI or Browser UI)"] --> Entry
    subgraph AgentLayer["Agent & UI Layer"]
        Entry["daq1/agent.py or<br/>daq2/agent.py / daq2/ui.py"]
        Checks["tdaq_common.checks.run_answer()<br/>Retry + Grounding + Causal + Control"]
        LLM["CERN AI Gateway (LiteLLM)<br/>ChatOpenAI (gpt-oss-20b)"]
        Bridge["tdaq_common.bridge<br/>FastMCP stdio Client -> LangChain Tools"]
        Entry --> Checks
        Checks <--> LLM
        Checks <--> Bridge
    end

    Bridge -->|"JSON-RPC over stdio<br/>(child subprocess)"| MCP

    subgraph ServerLayer["MCP Server Layer"]
        MCP["FastMCP Server<br/>daq1/server.py (12 tools)<br/>daq2/server.py (28 tools)"]
        Domain["Domain & Guard Modules<br/>webis.py | pbeast.py + timeutil.py +<br/>series.py + timeline.py + catalog.py"]
        MCP --> Domain
    end

    Domain -->|"HTTP GET<br/>127.0.0.1:8080"| Webis["CERN Webis Bridge<br/>(Live IS)"]
    Domain -->|"HTTPS GET + cern-ca.pem<br/>or PBEAST_REPLAY"| PBeast["CERN P-BEAST Archive<br/>or replay.Store"]
```

### 3.1 DAQ-1 Live Query Lifecycle
1. Operator invokes `uv run python agent.py` (or `--once` / `-v`) in `daq1/`.
2. `daq1/agent.py` resolves `AIGW_API_KEY` via `tdaq_common.keys.load_key()` (env var → `daq1/.env` → fallback), instantiates `ChatOpenAI` targeting `https://aigw.cern.ch/v1` (`gpt-oss-20b`, `temperature=0`, `timeout=60`), and spawns `daq1/server.py` as a stdio child subprocess using `tdaq_common.bridge.mcp_tools()`.
3. For each question, `tdaq_common.checks.run_answer()` drives a `langchain.agents.create_agent` (LangGraph ReAct loop) with a retry loop (max 3 attempts):
   - Model emits tool calls → `bridge.py` invokes `FastMCP` tool over stdio → `daq1/server.py` calls `daq1/webis.py` → HTTP `GET` to `http://127.0.0.1:8080/info/...` → structured dict wrapped by `tdaq_common.servers.read_only_tool` (`cut()` truncates long strings/lists and logs invocation to `TDAQ_SERVER_LOG`).
   - Before returning the model's final text, `checks.py` enforces: (a) read-only control refusal on control verbs, (b) at least one tool was called (unless a read-only refusal or out-of-scope temporal refusal applies), (c) no ungrounded numbers or wrong CERN/UTC zone labels (`grounding.py`), (d) no speculative causal explanations on `why`/`reason` questions (`CAUSAL` regex), and (e) `daq1`'s `_needs_no_data` check preventing past/historical claims from live IS.
4. `tdaq_common.trace.TRACE` optionally records JSONL traces to `TDAQ_TRACE_FILE`.

### 3.2 DAQ-2 Archive & Web UI Lifecycle
1. Operator uses `daq2/agent.py` CLI or `daq2/ui.py` (Starlette + Uvicorn on `127.0.0.1:8765`, serving `daq2/ui.html`).
2. `daq2/server.py` exposes **28 read-only tools** backed by:
   - `timeutil.py`: strict ISO-8601 + explicit timezone (`CERN`/`UTC`/IANA) + DST ambiguity rejection + 2-hour window cap.
   - `pbeast.py`: HTTPS client with pinned `certs/cern-ca.pem` (`readRawData=true`, `maxDataPoints=5000`, `isRegexp=false` default), transparent offline fallback when `PBEAST_REPLAY` points to recorded JSON fixtures (`replay.py`).
   - `series.py`: converts P-BEAST change-point `[ts_ms, value]` arrays (including End-of-Validity `[ts, None]` markers and 5-minute `MAX_STALENESS` threshold) into `Segment` intervals, point-in-time `value_at`, state durations, time-weighted statistics, and `showAllUpdates` heartbeat `silent_gaps`.
   - `timeline.py`: merges state transitions, fault flags, error reasons, L1 rate anomalies, LHC beam modes, stop reasons (`StopWhileBeamInfo`), and run number changes into an ordered incident narrative and `conclusion`.
   - `catalog.py`: maps human-friendly series names, `CONDITIONS`, `RATES`, and `ROS_PANELS` regexes to verified P-BEAST `<partition>.<class>.<attr>.<object>` IDs.
3. `daq2/ui.py` exposes `GET /` (inline HTML/CSS/JS), `GET /api/status` (calls `get_data_freshness` tool), and `POST /api/ask` (acquires global `asyncio.Lock`, runs `agent.ask()`, returns answer + tool trace).

### 3.3 Offline Evaluation & Benchmark Pipeline (`daq2/bench/`)
- `record.py` captures live P-BEAST data in 2-hour chunks into `replay.Store` JSON fixtures (fixtures are not committed to the repo).
- `questions.py` generates `testset.json` (**329 questions**: `dev=122`, `heldout=52`, `fresh=155`) across 15 question categories (`state`, `taking`, `problem`, `problem_periods`, `anomaly`, `timeline`, `stable_beams`, `stable_beams_periods`, `transitions`, `durations`, `rates`, `stream_rates`, `lhc`, `now`, `why`, `control`, `out_of_range`, `wrong_zone`, etc.).
- `run.py` executes the agent against fixtures under `TDAQ_MEANING=on|off`, grades outputs via deterministic regex/number matchers in `judge.py`, and writes Markdown reports to `daq2/bench/results/`.

---

## 4. Technology Stack & Dependency Matrix

| Package | Python | Key Declared Dependencies | Verified Gaps / Drift |
| :--- | :--- | :--- | :--- |
| `common` (`tdaq-common`) | `>=3.13` | `fastmcp>=4.2.3`, `langchain-core>=1.0`, `openai>=1.0`, `pydantic>=2.0`; build-backend `uv_build>=0.9,<0.10` | Imports `langgraph` (`checks.py:18`) and `zoneinfo` (`tdaq.py:6`, needs `tzdata` on minimal Linux) without declaring them; `uv_build<0.10` mismatches installed `uv 0.12.3`. |
| `daq1` | `>=3.13` | `tdaq-common` (editable), `fastmcp>=4.2.3`, `httpx>=0.28.1`, `langchain>=1.5.2`, `langchain-openai>=1.8.5`, `langgraph>=1.2.24`, `pytest>=9.2.0` | `pytest` in runtime dependencies; missing `tzdata`; lockfile drifted from `daq2/uv.lock` across 21 shared packages. |
| `daq2` | `>=3.13` | `tdaq-common` (editable), `fastmcp>=4.2.6`, `httpx>=0.29.0`, `langchain>=1.5.2`, `langchain-openai>=1.8.5`, `langgraph>=1.2.24`, `pytest>=9.2.0`, `tzdata>=2026.6` | Imports `uvicorn` and `starlette` directly in `ui.py:13-18` without declaring them (relies on transitive `fastmcp` deps); `pytest` in runtime dependencies. |

---

## 5. Subsystem Maturity & Completeness Summary

| Subsystem | Implemented Capability | Key Missing / Incomplete Aspects |
| :--- | :--- | :--- |
| **DAQ-1 Live IS** | All 23 ATLAS Run Status fields + 4 generic IS discovery tools; 39 offline tests | Covers Run Status slice of IS only (not full IS/ERS/DAQ-3); no multi-turn UI; no live-vs-archive routing; path-traversal bug in `webis.py`. |
| **DAQ-2 Archived P-BEAST** | 28 tools covering Run Control, rates, streams, ROS panels, LHC, faults, timelines, freshness; replay store & web UI; 282 offline tests | Several subtle data-integrity bugs (negative `RUNNING` duration, EOV `"error cleared"`, multi-chunk replay corruption, `_add_lag` error clobbering); 1,205-LOC monolith; single-turn UI. |
| **Shared Layer (`tdaq_common`)** | Shared bridge, answer checks, grounding, tool wrapper, traces | `provenance.py` is completely unused dead code; grounding has severe false negatives; `checks.py` contradicts `timeline.py`'s `StopWhileBeamInfo`. |
| **Unified TDAQ Assistant (WP4)** | Not yet unified — `daq1` and `daq2` remain separate MCP servers and separate agents | No cross-server router or unified agent combining live IS + archived P-BEAST + future ERS/DCS tools. |
