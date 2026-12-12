# 06 — Performance Assessment

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Method:** Static complexity analysis, I/O call-graph tracing, memory/allocation review, and offline test timing (344 tests in ~10s). Live CERN RTT latencies are estimated structurally and explicitly flagged where unmeasured.

---

## 1. Bottleneck Inventory (Ranked by Real-World Impact)

### 1.1 Per-Request `httpx.Client`, Disk CA Reload & Sequential HTTP Fan-Out (`ISS-018`) — **HIGH**
- **Where:** `daq2/pbeast.py:28-59`, `daq2/server.py`, `daq1/webis.py`, `daq1/server.py`
- **Mechanism:**
  1. Every `pbeast.get_json()` call executes `ssl.create_default_context()`, reads and parses `daq2/certs/cern-ca.pem` + system CA roots from disk, creates a fresh `httpx.Client()`, opens a new TCP + TLS 1.2/1.3 handshake to CERN, sends **1** GET, and closes the socket.
  2. Multi-series tools execute all upstream calls **strictly sequentially**:
     - `get_data_freshness` / `_newest`: **~13 sequential HTTPS requests** (binary search + duplicate `pubs(lo)` call).
     - `get_incident_timeline`: **8+ sequential HTTPS requests** (RC state, fault, errors, badChildren, L1 rate, LHC beam mode, StopWhileBeamInfo, run number).
     - `get_lhc_at`: **7 sequential HTTPS requests**.
     - `get_rates_at`: **6 sequential HTTPS requests**.
     - `daq1/server.py:get_partition_overview`: **6 sequential HTTP requests** (including fetching `RunParams.RunParams` **twice**).
- **Impact:** At a typical 30–120 ms CERN/VPN RTT plus TLS handshake (~2–3 RTTs), a single `get_incident_timeline` or `get_data_freshness` tool call spends **1–4+ seconds purely on redundant handshakes and serial waiting**—before the LLM even starts generating tokens.
- **Optimization:**
  - Cache `ssl.SSLContext` keyed by CA bundle path + keep a module-level thread-safe `httpx.Client` (`max_connections=20`, `max_keepalive_connections=10`, granular connect/read timeouts).
  - Replace `_newest()` binary search with exponential backward lookback (`15m → 2h → 12h → 2d → ...`), cutting ~13 requests down to **~1–3 requests** in normal operation (`ISS-017`).
  - Parallelize independent read-only series fetches in multi-series tools via a bounded `ThreadPoolExecutor(max_workers=4)` (gentle on CERN P-BEAST while cutting latency ~3–4×).
  - Deduplicate `RunParams.RunParams` in `daq1/server.py:get_partition_overview`.

### 1.2 Global `asyncio.Lock` Serialization in Web UI & Unlocked Cache Races (`ISS-019`) — **HIGH**
- **Where:** `daq2/ui.py:26-27,59-70`, `daq2/server.py:59,99-102,118-137`, `common/tdaq_common/trace.py`
- **Mechanism:**
  - `daq2/ui.py` holds a single global `asyncio.Lock` across the entire `POST /api/ask` lifecycle (LLM inference + retries + MCP calls, up to 180s). Two shifters asking questions concurrently are completely serialized: throughput is capped at **1 active query per server**.
  - Inside `daq2/server.py`, `_fresh` has no lock—concurrent FastMCP worker threads trigger redundant `_newest()` cache stampedes (13 HTTP calls × N threads).
- **Optimization:**
  - Isolate per-request tool-call capture using `contextvars.ContextVar` instead of mutating shared globals (`calls` / `TRACE`).
  - Replace global `asyncio.Lock` with a configurable `asyncio.Semaphore(4)` so concurrent shifters execute in parallel without overwhelming the gateway.
  - Protect `_fresh` with a `threading.Lock` (or single-flight refresh) and explicit TTL.

### 1.3 Fixed LLM Prompt & Tool-Schema Token Overhead (`ISS-021`) — **HIGH**
- **Where:** `daq2/server.py` (28 tools), `daq2/agent.py` (`system_prompt`)
- **Measured Footprint:**
  - 28 tool definitions + verbose docstrings: **24,086 characters (~6,021 tokens)**.
  - `daq2/agent.py` system prompt: **4,658 characters (~1,164 tokens)**.
  - **Total fixed input per LLM turn: ~7,185 tokens** (before conversation, tool outputs, or retries). On a 3-step ReAct loop with 1 retry, the model re-ingests **~28,000–35,000 input tokens** for a single question.
- **Optimization:**
  - Tighten verbose docstring repetition (e.g., repeated timezone/window boilerplate repeated on every tool) and consolidate overlapping `*_at` / `*_periods` / discovery tools where justified, targeting **35–45% reduction (~2,500–3,200 tokens saved per turn)**.

### 1.4 O(N²) Period-Sweep Scans & Redundant Allocations (`ISS-020`) — **HIGH**
- **Where:** `daq2/series.py:68-79` (`value_at`), `daq2/server.py:350-351` (`get_taking_data_periods`), `daq2/server.py:405-414` (`_scan_rates`)
- **Mechanism:**
  - `value_at(segs, t)` performs an O(N) list comprehension `[s for s in segs if s.start <= t]` on every invocation.
  - For a dense 2-hour L1 rate series (`MAX_POINTS = 5,000`), `_scan_rates` and `get_taking_data_periods` iterate over `O(N)` boundary marks and call `value_at()` per mark → **O(N²)** (~25–50 million comparisons + thousands of temporary lists).
  - Weighted median in `_scan_rates` materializes an expanded list proportional to weights/intervals rather than sorting `(value, weight)` tuples and scanning cumulative weight.
- **Optimization:**
  - Replace linear scan in `value_at()` with `bisect.bisect_right(segs, t, key=lambda s: s.start)` (**O(log N)**, zero temporary list).
  - Replace expanded weighted-median list with an **O(N log N)** cumulative-weight pass over sorted `(val, duration)` pairs.

### 1.5 Offline Replay Loading, Double Scans & Doubled Memory (`ISS-036`) — **MEDIUM**
- **Where:** `daq2/replay.py:71-92,106,162-163`
- **Mechanism:**
  - `replay.py:106` executes `self._updates(i, lo, hi)` **twice** per matching series (`if self._updates(...)` then returns `self._updates(...)`).
  - `Store.load()` re-sorts and re-merges (`_merge` + `_join` + `json.dumps` sort keys) on **every file** in a fixture directory → **O(F² · N log N)**.
  - Retains **both** `s["points"]` and `s["intervals"]` in memory permanently even though `_select()` only reads `intervals` once constructed.
  - `@lru_cache` on `store(directory)` keys on raw string path (`"./fixtures"` vs `"/abs/fixtures"` loads two full copies into RAM).
- **Optimization:**
  - Walrus operator on line 106; accumulate raw data across files and merge/sort once; drop `points` after building canonical `intervals`; normalize `Path(directory).resolve()` before caching.

### 1.6 Minor Algorithmic Hotspots (`ISS-035`, `ISS-029`, `ISS-040`) — **LOW–MEDIUM**
- `timeline.py:97-98` (`error_events`): O(K²) list membership `r not in before` during 200+ error floods → use `set` lookup (O(K)).
- `common/tdaq_common/servers.py` (`cut()`): caps string/list lengths but not dict key counts or total serialized JSON size; a 500-attribute IS object can emit >500 KB into the LLM context window → enforce a hard serialized byte ceiling (e.g., 32 KB) + max dict keys.

---

## 2. Expected Performance Gains (Post-Upgrade Summary)

| Metric | Current State | Post-Upgrade Target | Primary Drivers |
| :--- | :--- | :--- | :--- |
| Multi-series tool network latency (`get_incident_timeline`, `get_lhc_at`) | 7–8 serial TCP+TLS handshakes + CA disk loads | 1 pooled TLS session + 4-way bounded parallel GETs (**~3–6× faster**) | `ISS-018` |
| `get_data_freshness` HTTP calls | ~13 sequential HTTPS requests | 1–3 pooled requests (normal lag) | `ISS-017`, `ISS-018` |
| Dense 2h period/anomaly CPU scan (`N=5000`) | O(N²) (~25–50M ops) | O(N log N) (~60K ops) | `ISS-020` |
| Web UI concurrent throughput | 1 request globally (up to 180s head-of-line block) | 4+ concurrent users via `Semaphore` + `ContextVar` | `ISS-019` |
| Fixed LLM input tokens/turn (`daq2`) | ~7,185 tokens/turn | ~4,000–4,600 tokens/turn (~35–45% savings) | `ISS-021` |
| Replay fixture memory & load time | 2× RAM (`points` + `intervals`), O(F²·N log N) load | ~1× RAM (`intervals` only), O(F·N log N) load | `ISS-001`, `ISS-036` |
