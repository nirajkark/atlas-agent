# DAQ-Agents Architecture (Deliverable 1 — Current State on `testing`)

This document describes the **currently implemented** architecture of the ATLAS DAQ read-only MCP agents on branch `testing` (baseline commit `a47a8fd`), aligned with work packages **DAQ-WP2**, **DAQ-WP3**, and **DAQ-WP4** of the Technical Project Description.

> **Target Production Architecture & Decisions:** For the target multi-service production architecture (`tdaq-contracts`, `tdaq-runtime`, `services/is_live`, `services/is_archive`, `evals/`, and onboarding path for `pmg`, `config_oks`, and `ers`), see:
> - [docs/PRODUCTION_ARCHITECTURE.md](PRODUCTION_ARCHITECTURE.md) — Target 6-layer production architecture, repository structure, file migration map, and phased roadmap.
> - [docs/adr/README.md](adr/README.md) — Architectural Decision Records (`ADR-001` through `ADR-008`).
> - [docs/ADDING_A_SERVICE.md](ADDING_A_SERVICE.md) — Step-by-step onboarding runbook for future service teams.

---

## 1. High-Level Architecture

Each DAQ online service has its **own independent MCP server and CLI agent**, built on a single reusable MCP framework (`common/tdaq_common/`):

```
+----------------------------+          +---------------------------------+
|  DAQ-1 Agent (daq1/agent)  |          |  DAQ-2 Agent (daq2/agent)       |
|  LangGraph + CERN AI GW    |          |  LangGraph + CERN AI GW         |
|  --history on/off, -v      |          |  --history on/off, -v           |
+-------------+--------------+          +---------------+-----------------+
              | MCP (JSON-RPC over stdio)               | MCP (JSON-RPC over stdio)
              v                                         v
+----------------------------+          +---------------------------------+
|  DAQ-1 MCP Server          |          |  DAQ-2 MCP Server               |
|  (daq1/server.py)          |          |  (daq2/server.py)               |
|  Read-only IS via Webis    |          |  Read-only Archive via P-BEAST  |
+-------------+--------------+          +---------------+-----------------+
              | HTTP GET (?format=json)                 | HTTPS GET (CERN CA)
              v                                         v
+----------------------------+          +---------------------------------+
|  Webis -> Live IS          |          |  P-BEAST REST API               |
+----------------------------+          +---------------------------------+
```

Both agents reuse **`common/tdaq_common/`** (the DAQ-WP2 MCP framework model), so future DAQ-WP4 agents (e.g., Configuration, Error Reporting System, Process Management) can be implemented using the exact same patterns.

---

## 2. Reusable MCP Framework (`common/tdaq_common/` — DAQ-WP2)

| Module | Responsibility |
|--------|----------------|
| `servers.py` | `@read_only_tool` decorator: attaches MCP `readOnlyHint=True`, converts service exceptions to structured `{available: false, reason, detail}` dicts, enforces string/list/dict/byte size caps (64 KB), captures backend HTTP GET queries (`_debug_queries`) for `-v` debugging, and optionally writes JSONL audit logs (`TDAQ_SERVER_LOG`). |
| `validation.py` | Reusable input validation: rejects empty/placeholder arguments (`""`, `"dummy"`, `"<partition>"`, etc.), matches partition/server/class names case-insensitively against real backend lists, detects accidental table/terminal pastes, and provides multi-line terminal input (`read_terminal_input`). *(Note: greeting and tool-meta regex detectors were removed in commit `0ee96a2`.)* |
| `bridge.py` | Exposes MCP server tools to LangGraph/LangChain via `StructuredTool`, strips `_debug_queries` before returning JSON to the LLM, and prints tool invocations, exact backend HTTP queries, and latencies when `-v` is enabled. |
| `checks.py` | Shared orchestration loop: immediate clarification prompt for pasted tables (`0.0 s`, 0 tool calls), `VerboseLLMCallback` for logging exact UTC + CERN timestamps of every LLM request, no forced tool calls on non-telemetry replies (greetings, help, clarifications, read-only refusals), one retry if a reply states telemetry without calling a tool, retries for malformed tool calls and gateway 5xx errors, and post-answer grounding verification. *(Note: the pre-LLM control-verb regex filter was removed in commit `1cec23d`; read-only safety is enforced structurally by `GET`-only clients and prompt rules.)* |
| `grounding.py` | Verifies that numbers, dates, and clock times (with zone labels) cited in the LLM answer actually appear in the raw tool results or question, warning below the reply (`[Check: ...]`) without rewriting if anything is ungrounded. |
| `tdaq.py`, `vocabulary.py`, `keys.py`, `provenance.py`, `trace.py` | Shared dual-zone time formatting (`Europe/Zurich` + `UTC`), HTML/control-char text sanitization, shared TDAQ vocabulary text, API key loading, provenance validation, and structured JSONL execution traces. |

---

## 3. Agent-to-Service Communication Protocols

### 3.1 DAQ-1 — Live Information Service (`daq1/`)
- **Transport:** MCP over stdio (`PythonStdioTransport` launching `daq1/server.py`).
- **Backend protocol:** Read-only HTTP `GET` requests to Webis (`WEBIS_URL`, `?format=json`).
  - `/info/current` — list active partitions
  - `/info/current/<partition>/is` — list IS servers in a partition
  - `/info/current/<partition>/is/<server>` — list objects in one IS server
  - `/info/current/<partition>/is/<server>/<server>.<object>` — read one IS object
- **Validation:** Every partition-scoped tool validates `partition` case-insensitively against live Webis partitions. `list_is_objects` and `read_is_object` also require and validate `server` case-insensitively against live IS servers; omitting `server` returns `reason="server_required"` with the list of valid servers. *(Current `testing` behavior from commit `5632b6e`: `get_run_state` and `get_partition_overview` report partitions absent from Webis as `available=True, present_in_is=False, running=False`. Target production behavior in [ADR-002](adr/ADR-002-strict-unknown-partitions.md) replaces this with strict `available=False` + edit-distance typo suggestions.)*
- **Tool surface (10 tools):** `list_partitions`, `list_is_servers`, `list_is_objects`, `read_is_object`, `get_run_state`, `get_controllers`, `get_run_info`, `get_run_timing`, `get_event_counters`, `get_partition_overview`.
- **Scope:** Strictly IS via Webis. TDAQ-release agnostic (depends only on the Webis endpoint). PMG is not involved.

### 3.2 DAQ-2 — Archived Information Service (`daq2/`)
- **Transport:** MCP over stdio (`PythonStdioTransport` launching `daq2/server.py`).
- **Backend protocol:** Read-only HTTPS `GET` requests to the P-BEAST REST API (`PBEAST_URL`, verified against bundled CERN CA chain `daq2/certs/cern-ca.pem`):
  - `health`, `getPartitionNames`, `getClassNames`, `getAttributeNames`, `getObjectNames`, `readSeries` (`readRawData=true`, `isRegexp=false` by default, `nextInterval=0`, `maxDataPoints=5000`; `get_stream_rates_at` and `get_controllers_at` use hardcoded internal `isRegexp=true`, with `get_controllers_at` refusing regex fan-out above 100 controllers).
- **Tool surface (18 tools):** `pbeast_health`, `list_partitions`, `list_classes`, `list_attributes`, `list_objects`, `list_known_series`, `get_series`, `get_state_at`, `get_state_transitions`, `get_rc_commands`, `get_state_durations`, `get_run_at`, `get_controllers_at`, `get_counter_change`, `get_rates_at`, `get_rate_statistics`, `get_stream_rates_at`, `get_lhc_at`.
- **Validation:**
  - Case-insensitive validation of `partition` (`getPartitionNames`) and `is_class` (`getClassNames`) before `readSeries` calls.
  - Strict ISO-8601 timestamp and timezone validation (`daq2/timeutil.py`): never assumes a timezone, rejects ambiguous DST times and seasonal CET/CEST mismatches, enforces a 2-hour window cap.
  - No silent `partition="ATLAS"` defaults; missing partitions prompt the user.
  - `get_state_transitions` supports both explicit time intervals (`start` + `end`) and `last_n` transitions (either within an interval or searching backwards from `end` / newest archive time).

---

## 4. LLM Orchestration & Observability

- **Client:** `ChatOpenAI` pointed at CERN AI Gateway (`https://aigw.cern.ch/`), configurable via `-m <model>` (e.g., `gpt-oss-20b`, Qwen family), with `temperature=0` and configurable `--seed` (default `0`).
- **Conversation History:** Toggleable via `--history on|off` or `--no-history` so operators can use follow-up context interactively (carrying over the active partition and explicitly naming it in answers) while testers can run isolated, repeatable single-turn checks.
- **Verbose Logging (`-v`):** Prints:
  1. Exact UTC + CERN timestamp of every LLM request (`[llm] ...`) for matching against CERN AI Gateway logs.
  2. Every MCP tool call with arguments and latency (`[tool] ...`).
  3. Every raw backend HTTP query (`[webis] GET ...` / `[pbeast] GET ...`) with full query parameters.
