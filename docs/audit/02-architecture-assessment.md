# 02 — Architecture Assessment

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Focus:** Structural boundaries, coupling/cohesion, sync/async design, extensibility toward unified WP4 architecture.

---

## 1. Architectural Strengths (Preserve These)

Before critiquing weaknesses, several genuinely sound architectural choices deserve preservation:

1. **Strict Read-Only MCP Boundary:** Every tool in both `daq1` and `daq2` wraps HTTP `GET`-only operations through `tdaq_common.servers.read_only_tool`, attaching MCP `ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)`. Control/write operations do not exist at the protocol layer—not merely by prompt instruction.
2. **Domain-Semantics Layer Over Raw Telemetry:** Rather than dumping raw P-BEAST arrays onto a 20B LLM, `daq2` encodes ATLAS-specific semantics deterministically in Python (`series.py`, `timeline.py`, `timeutil.py`)—handling change-point storage, End-of-Validity (`None`) markers, 5-minute staleness, `showAllUpdates` silent gaps, and Geneva DST transitions.
3. **Structured `available: false` Contract:** Both servers return structured JSON dicts with explicit `available`, `reason`, and contextual notes instead of raising raw tracebacks to the LLM.
4. **Offline Replayability Concept:** Intercepting P-BEAST HTTP requests at `pbeast.get_json()` via `PBEAST_REPLAY` enables deterministic offline unit tests and reproducible agent evaluations without CERN network access.
5. **Lightweight Shared Core (`tdaq-common`):** Extracting `bridge.py`, `checks.py`, `grounding.py`, `servers.py`, `tdaq.py`, and `trace.py` avoids duplicating the agent harness across DAQ-1 and DAQ-2.

---

## 2. Structural Weaknesses & Architectural Bottlenecks

### 2.1 `daq2/server.py` Is a 1,205-LOC God Module (`ISS-021`)
`daq2/server.py` conflates six distinct responsibilities in a single file:
- Freshness probing & binary search caching (`_newest`, `_fresh`, `_add_lag`),
- Time/window parsing and normalization (duplicated 10+ times across tools),
- Domain analytics & multi-series sweep-line algorithms (4× duplicated period-sweep loops in `get_taking_data_periods`, `get_problem_periods`, `get_stable_beams_periods`, and `_scan_rates`),
- Tool response formatting & LHC/ROS string rendering,
- 28 FastMCP tool definitions and 24 KB of verbose LLM-facing docstrings,
- Import-time ablation mutation (`if os.environ.get("TDAQ_MEANING") == "off": mcp.local_provider.remove_tool(...)` — brittle coupling to FastMCP internal `local_provider` API).

Additionally, `daq2/server.py` and `daq2/timeline.py` exhibit **bidirectional semantic coupling**: `server.py` builds rate anomalies and passes them into `timeline.py`, while `timeline.py` constructs `conclusion` prose that `server.py` returns verbatim—causing a hidden contract breakage with `common/tdaq_common/checks.py` (`ISS-012`).

### 2.2 Unintegrated Dead-Code Provenance Layer (`ISS-022`)
`common/tdaq_common/provenance.py` defines Pydantic models (`Provenance`, `ToolResult`) intended to enforce uniform response envelopes across DAQ-1 and DAQ-2 (and listed as "done" in `plan/upgrade-plan.md`). In reality:
- Neither `daq1/server.py`, `daq2/server.py`, nor `tdaq_common/servers.py` imports it.
- Its schema cannot even validate DAQ-2's current payloads: `Provenance.series: str | None` fails Pydantic validation whenever multi-series tools (`get_taking_data_periods`, `get_rate_anomalies`, `get_stable_beams_at`, `get_stable_beams_periods`) return `series: list[str]`.
- `daq1/server.py` uses inconsistent keys (`is_updated_time`, `running_basis`, and omits `source` on `list_*` / `get_partition_overview`).

### 2.3 Synchronous I/O Inside Async Agent/Web Loops & Single-Lock Serialization (`ISS-018`, `ISS-019`)
```mermaid
sequenceDiagram
    participant U1 as Shifter A (Browser)
    participant U2 as Shifter B (Browser)
    participant UI as daq2/ui.py (asyncio)
    participant Lock as Global asyncio.Lock
    participant MCP as Single stdio MCP Child
    participant PB as CERN P-BEAST

    U1->>UI: POST /api/ask
    UI->>Lock: acquire()
    U2->>UI: POST /api/ask (blocked up to 180s!)
    UI->>MCP: tool call (stdio)
    loop 3 to 13 sequential HTTP calls
        MCP->>PB: New TCP + TLS + reload cern-ca.pem
        PB-->>MCP: JSON
    end
    MCP-->>UI: result
    UI->>Lock: release()
    UI-->>U1: JSON
```

Three concurrency defects compound each other:
1. **Per-request `httpx.Client` + disk CA load (`pbeast.py:28-59`, `webis.py`)**: Zero HTTP keep-alive or TLS session reuse across 3–13 sequential calls per tool invocation.
2. **Global mutable state without thread synchronization**:
   - `daq2/server.py:59` (`_fresh` dict) is read/written across FastMCP worker threads without a lock (race condition + cache stampede).
   - `common/tdaq_common/trace.py` (`TRACE`) is a process-wide mutable singleton mutated during concurrent requests.
   - `daq2/replay.py` (`@lru_cache store()`) caches mutable `Store` objects by unnormalized raw path string with no cold-load lock.
3. **Global `asyncio.Lock` in `daq2/ui.py:26-27`**: Because `ui.py` shares a single mutable `calls` list across `bridge.py` and reads the global `agent.TRACE`, it wraps the entire LLM + MCP call (up to 180s) in one global lock—turning an async ASGI server into a single-user queue. Worse, if the stdio MCP child process crashes, `ui.py` has no health-check recovery or respawn mechanism.

### 2.4 Flat-Module Packaging & Workspace Drift (`ISS-025`)
- `daq1/` and `daq2/` are flat script directories rather than proper Python packages (`daq1/server.py`, `daq2/series.py`, `daq2/errors.py`), forcing `sys.path.insert(0, ...)` hacks in `daq2/test_replay.py` and risking stdlib/third-party name collisions (e.g., `errors`, `series`, `catalog`).
- `daq1` and `daq2` maintain separate `uv.lock` files (not a `uv` workspace) that have drifted across **21 shared packages**, declare `pytest` as a runtime dependency, and omit direct imports (`langgraph` in `common`, `tzdata` in `common`/`daq1`, `uvicorn` & `starlette` in `daq2`).

### 2.5 Unpreparedness for Unified Multi-Source WP4 Architecture
The CERN deliverables envision a unified assistant spanning live IS (DAQ-1), archived P-BEAST (DAQ-2), Error Reporting System (ERS), and Run Control/Process Management. Current blockers to clean composition:
- **Tool name collisions:** Both `daq1/server.py` and `daq2/server.py` define `list_partitions`. Combining both MCP servers in one agent without namespacing (`is_*` vs `pbeast_*`) will collide.
- **Token budget saturation:** `daq2` alone consumes **~7,185 fixed input tokens per turn** (24,086 chars across 28 tool schemas + 4,658 chars system prompt). Adding 12 DAQ-1 tools (~2,500+ tokens) and future ERS tools would push fixed schema overhead past 10k tokens per turn, severely degrading 20B-class tool selection.
- **Single-turn-only state model:** Both CLIs and `daq2/ui.py` discard conversation history after each turn, even though the system prompt explicitly tells the model to ask the operator clarifying questions (e.g., missing timezone or >2h window)—making follow-up replies fail to resolve the original question.

---

## 3. Target Architectural Direction (Without Over-Engineering)

Rather than a heavyweight rewrite (no microservices, no vector DB, no premature Kubernetes/Redis), the architecture needs four targeted structural upgrades:

1. **Split `daq2/server.py` into clean cohesive modules** (`daq2/freshness.py`, `daq2/analytics.py`, `daq2/tools/` grouped by domain, thin `server.py` wiring) and consolidate duplicated instant-parsing and sweep-line helpers.
2. **Enforce a real, versioned `ToolEnvelope` contract in `tdaq_common.provenance`** (supporting `series: str | list[str] | None`, standardized `available`/`reason`/`source`/`window`) wired into `read_only_tool`.
3. **Make HTTP transport pooled & request-scoped state isolated:** Pooled `httpx.Client` + cached `SSLContext` + bounded retries; `contextvars.ContextVar` (or per-call collector) replacing global `TRACE` & `ui.py`'s global `asyncio.Lock`; thread-safe TTL cache for `_fresh`.
4. **Consolidate overlapping DAQ-2 tools & adopt a `uv` monorepo workspace** (shared lockfile, `[dependency-groups]` for dev/test, explicit direct dependencies, and tool namespacing ready for multi-server WP4 routing).
