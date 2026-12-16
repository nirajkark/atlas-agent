# DAQ-Agents Architecture (Deliverable 1)

This document describes the architecture of the ATLAS DAQ read-only MCP agents on the `testing` branch, aligned with work packages **DAQ-WP2**, **DAQ-WP3**, and **DAQ-WP4** of the Technical Project Description.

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
| `validation.py` | Reusable input validation: rejects empty/placeholder arguments (`""`, `"dummy"`, `"<partition>"`, etc.), matches partition/server/class names case-insensitively against real backend lists, detects accidental table pastes, greetings, and tool-meta questions. |
| `bridge.py` | Exposes MCP server tools to LangGraph/LangChain via `StructuredTool`, strips `_debug_queries` before returning JSON to the LLM, and prints tool invocations, exact backend HTTP queries, and latencies when `-v` is enabled. |
| `checks.py` | Shared orchestration loop: immediate read-only refusal for control verbs, immediate clarification prompt for pasted tables (0 tool calls), `VerboseLLMCallback` for logging exact UTC + CERN timestamps of every LLM request, no forced tool calls on greetings/help/clarifications, retries for malformed tool calls and gateway 5xx errors, and post-answer grounding verification. |
| `grounding.py` | Verifies that numbers and timestamps cited in the LLM answer actually appear in the raw tool results, warning below the reply if anything is ungrounded. |
| `tdaq.py`, `keys.py`, `provenance.py`, `trace.py` | Shared dual-zone time formatting (`Europe/Zurich` + `UTC`), API key loading, provenance checks, and structured execution traces. |

---

## 3. Agent-to-Service Communication Protocols

### 3.1 DAQ-1 — Live Information Service (`daq1/`)
- **Transport:** MCP over stdio (`PythonStdioTransport` launching `daq1/server.py`).
- **Backend protocol:** Read-only HTTP `GET` requests to Webis (`WEBIS_URL`, `?format=json`).
  - `/info/current` — list active partitions
  - `/info/current/<partition>/is` — list IS servers in a partition
  - `/info/current/<partition>/is/<server>` — list objects in one IS server
  - `/info/current/<partition>/is/<server>/<server>.<object>` — read one IS object
- **Validation:** Every partition-scoped tool validates `partition` case-insensitively against live Webis partitions. `list_is_objects` and `read_is_object` also require and validate `server` case-insensitively against live IS servers; omitting `server` returns `reason="server_required"` with the list of valid servers.
- **Scope:** Strictly IS via Webis. TDAQ-release agnostic (depends only on the Webis endpoint). PMG is not involved.

### 3.2 DAQ-2 — Archived Information Service (`daq2/`)
- **Transport:** MCP over stdio (`PythonStdioTransport` launching `daq2/server.py`).
- **Backend protocol:** Read-only HTTPS `GET` requests to the P-BEAST REST API (`PBEAST_URL`, verified against bundled CERN CA chain `daq2/certs/cern-ca.pem`):
  - `health`, `getPartitionNames`, `getClassNames`, `getAttributeNames`, `getObjectNames`, `readSeries` (`readRawData=true`, `isRegexp=false`, `nextInterval=0`, `maxDataPoints=5000`).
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
