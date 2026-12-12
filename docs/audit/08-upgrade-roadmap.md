# 08 — Comprehensive Upgrade Roadmap

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Scope Note:** **DevOps / Docker / CI-CD / Production Deployment** items are intentionally deferred per user instruction. Every roadmap item below focuses on correctness, security, architecture, performance, AI reliability, UX, testing, and documentation—and can be executed and verified offline (plus optional live CERN smoke checks) in clean git checkpoints on branch `suyash`.

---

## Dependency Graph (Optimal Execution Sequence)

```mermaid
flowchart TD
    P0A["P0.1 Security & Input Validation<br/>ISS-005, ISS-006, ISS-008, ISS-027"]
    P0B["P0.2 Core Data & Temporal Bugs<br/>ISS-001, ISS-002, ISS-010, ISS-011,<br/>ISS-013, ISS-014, ISS-015, ISS-016, ISS-017"]
    P0C["P0.3 Guardrail Contradiction Fix<br/>ISS-012, ISS-028"]

    P1A["P1.1 Packaging, Env & Test Isolation<br/>ISS-025, ISS-039"]
    P1B["P1.2 Provenance & Common Bridge/Server<br/>ISS-022, ISS-029, ISS-038, ISS-040"]
    P1C["P1.3 Grounding & Prompt-Injection Hardening<br/>ISS-007, ISS-009"]
    P1D["P1.4 Secondary Core & DAQ-1/DAQ-2 Fixes<br/>ISS-026, ISS-030, ISS-031, ISS-033, ISS-034, ISS-035"]

    P2A["P2.1 Transport Pooling, Retries & Replay Perf<br/>ISS-018, ISS-020, ISS-032, ISS-036"]
    P2B["P2.2 Concurrency & ContextVar Isolation<br/>ISS-019"]
    P2C["P2.3 Modularize daq2/server.py & Slim Schemas<br/>ISS-021"]
    P2D["P2.4 Scientific Benchmark & Judge Overhaul<br/>ISS-003, ISS-004, ISS-024, ISS-037"]

    P3A["P3.1 Web UI Security, A11y & Multi-Turn UX<br/>ISS-023"]
    P4A["P4.1 Unified WP4 Multi-Server Routing & Telemetry<br/>(Optional / Future Phase)"]

    P0A --> P1C
    P0B --> P1D
    P0B --> P2A
    P0C --> P1C
    P1A --> P1B
    P1B --> P1C
    P1B --> P2C
    P1D --> P2C
    P2A --> P2C
    P2B --> P3A
    P2C --> P2D
    P2C --> P4A
    P3A --> P4A
```

---

## Priority 0 — Critical Fixes (Security, Data Corruption & Broken Core Logic)

### UPG-01: Security Hotfixes & Public-Repo Hygiene (`ISS-005`, `ISS-006`, `ISS-008`, `ISS-027`)
- **What changes:**
  1. Per-segment `urllib.parse.quote(seg, safe="")` + `.`/`..`/control-char rejection + `WEBIS_URL.rstrip("/")` in `daq1/webis.py`.
  2. Strict identifier validation in `daq2/pbeast.py:series_id()`, new `regex_series_id()` helper escaping partition/class/attr, and `try/except re.error` + pattern length/complexity guard in `daq2/replay.py`.
  3. Line-based `.env` parser in `common/tdaq_common/keys.py` (ignoring `#` comments, stripping surrounding quotes) and removal of duplicate parser in `daq1/probe_llm.py`.
  4. Replace `<personal-cern-login>` with `<username>` across `README.md`, `daq1/README.md`, `docs/DAQ-Projects-Architecture-Guide.md`.
- **Prerequisites:** None.
- **Verification:** Adversarial unit tests for path traversal, regex injection, ReDoS/invalid regex, commented `.env` keys; `grep -rn "<personal-cern-login>"` returns 0.
- **Regression Risks:** Low; ensure existing partition names containing `-`, `_`, `:` remain accepted.

### UPG-02: Data-Integrity & Temporal Correctness Fixes (`ISS-001`, `ISS-002`, `ISS-010`, `ISS-011`, `ISS-013`, `ISS-014`, `ISS-015`, `ISS-016`, `ISS-017`)
- **What changes:**
  1. `daq2/replay.py`: Compute & persist canonical `[start_ms, end_ms, value]` `intervals` per server reply in `add_series()` / `save()` / `load()` (`ISS-001`).
  2. `daq2/timeline.py`: Explicit `new is None` / `old is None` handling in `error_events()`, `fault_events()`, `run_events()`, `beam_events()`; cap `state_events()` `held_seconds` by `MAX_STALENESS` & track active pre-window stop steps (`ISS-002`, `ISS-016`).
  3. `daq2/timeutil.py`: Strict ISO-8601 datetime regex rejecting `"2025-10-20+02:00"` while supporting basic ISO (`ISS-013`).
  4. `daq2/series.py` & `daq2/pbeast.py`: Preserve literal `"unknown"` state separately from gap time in `durations()` + `1e-6` epsilon (`ISS-014`); catch `OverflowError` in `series.points()`, wrap `read_updates()` parsing, detect `4*MAX_POINTS` truncation (`ISS-015`).
  5. `daq2/server.py`: Cap `hi` in `get_state_durations()` silent-gap subtraction + handle trailing gap (`ISS-010`); switch `_add_lag()` from denylist to empty-data allowlist (`ISS-011`); replace `_newest()` binary search with backward exponential lookback (`ISS-017`).
- **Prerequisites:** None.
- **Verification:** Add unit tests reproducing every verified proof (3-point chunk merge, EOV error crash, `-1300s` `RUNNING` duration, `2025-10-20+02:00`, literal `"unknown"` state, microsecond `OverflowError`, non-monotonic 60d gap).
- **Regression Risks:** Medium — changing `series.durations()` return shape (if changed from flat dict) affects `daq2/server.py` and `test_series.py`; keep backwards-compatible helper or update all callers in one atomic commit.

### UPG-03: Fix `checks.py` State Machine & Resolve `StopWhileBeamInfo` Contradiction (`ISS-012`, `ISS-028`)
- **What changes:**
  1. Reset per-attempt flags cleanly on retry; fix `APITimeoutError` vs `APIConnectionError` order; fix retry message sequence so `HumanMessage` never directly follows `ToolMessage`.
  2. Run `CONTROL` detector before dispatch with refined action+target regex (covering `disable`/`clear`/`kill`/`abort`/`shutdown` without matching `"Start by telling me..."`).
  3. Exempt verbatim tool-recorded `stop_reason` / `error_reasons` facts from `CAUSAL` while blocking ungrounded speculation; fix negation handling (`"cannot say what caused..."`).
- **Prerequisites:** None.
- **Verification:** Expand `common/tests/test_checks.py` with every failure case from `ISS-012` and `ISS-028`.
- **Regression Risks:** Low–Medium; verify against all `why` and `control` cases in `daq2/bench/cases.py`.

---

## Priority 1 — Engineering Foundation (Packaging, Contracts, Guardrails & Secondary Bugs)

### UPG-04: Packaging Hygiene, Env Forwarding & Test Isolation (`ISS-025`, `ISS-039`)
- **What changes:**
  1. Forward `WEBIS_TZ` and `TDAQ_SERVER_LOG` in `daq1/agent.py` & `daq2/agent.py`.
  2. Add missing direct deps (`langgraph`, `tzdata`, `uvicorn`, `starlette`), move `pytest` to `[dependency-groups] dev`, update `uv_build`, and adopt a root `pyproject.toml` `uv` workspace unifying `daq1` and `daq2` lockfiles.
  3. Isolate `PBEAST_REPLAY`/`PBEAST_URL` in `daq2/conftest.py`; move judge tests out of `test_replay.py` into `daq2/bench/test_judge.py`.
- **Prerequisites:** None.
- **Verification:** `uv sync` + full `pytest` passes cleanly even when `PBEAST_REPLAY=/nonexistent` is set in the shell.
- **Regression Risks:** Low; verify editable `tdaq-common` imports from both `daq1/` and `daq2/`.

### UPG-05: Real `ToolEnvelope` / Provenance Contract & Common Wrapper Hardening (`ISS-022`, `ISS-029`, `ISS-038`, `ISS-040`)
- **What changes:**
  1. Fix `Provenance.series: str | list[str] | None` and wire lightweight envelope validation into `common/tdaq_common/servers.py:read_only_tool` (aligning `daq1` and `daq2` top-level keys).
  2. Fix `bridge.py` (`r.is_error`, `structured_content is not None`, `_name` collision, `default=str`); fix `servers.py` (`cut()` dict-key & 32 KB byte ceiling without string sentinels in `list[dict]`, thread-safe `OSError`-safe `_log()`, `async def` tool support).
  3. Clean up `catalog.py` (`run_control` consistency, `MappingProxyType`) and `errors.py` (`ErrorCode` `Literal`).
- **Prerequisites:** `UPG-04`.
- **Verification:** Schema contract test asserting every tool in `daq1` (12) and `daq2` (28) returns a valid `ToolEnvelope`.
- **Regression Risks:** Medium — `daq1/test_server.py` and `daq2/test_server.py` assertions on exact dict keys must be checked and updated deliberately where inconsistent (`is_updated_time` etc.).

### UPG-06: Telemetry-Only Grounding & Prompt-Injection Isolation (`ISS-007`, `ISS-009`)
- **What changes:**
  1. Refactor `grounding.py` to extract numbers/dates/timestamps exclusively from telemetry payload fields (excluding `source`/URLs/metadata), verify dates against source dates, preserve sign, cover negative/attached-unit/range/ratio/scientific formats, fix ISO `+01:00` and markdown `repair_zones()`.
  2. Sanitize external IS/error/LHC strings (`html.unescape` + tag/control strip + cap), separate raw operator messages from template-only `conclusion`, and namespace `daq1` `read_is_object` attributes under `"attributes"`.
- **Prerequisites:** `UPG-03`, `UPG-05`.
- **Verification:** Comprehensive adversarial test matrix in `common/tests/test_grounding.py` verifying all verified false-negative and false-positive proofs pass cleanly.
- **Regression Risks:** Medium — stricter grounding may catch previously unnoticed LLM rounding habits; validate against offline replay evals immediately after.

### UPG-07: Remaining Core, Simulator & DAQ-1 Reliability Fixes (`ISS-026`, `ISS-030`, `ISS-031`, `ISS-033`, `ISS-034`, `ISS-035`)
- **What changes:**
  1. `daq2/sim_pbeast.py`: Fix interval right-endpoint emission, add `prevInterval`/`showAllUpdates`, switch to `ThreadingHTTPServer` + 10s socket timeout + route/param validation + `Content-Length`, add `test_sim_pbeast.py`.
  2. `daq2/timeutil.py`, `series.py`, `timeline.py`: Apply all secondary edge-case fixes (`ISS-033`, `ISS-034`, `ISS-035`).
  3. `daq2/server.py`: Apply shared silent-`RUNNING` check across all 4 missing tools, guard non-numeric values in `get_stream_rates_at`/`get_counter_change`, add `maybe_downsampled()` to `_ros_metric` (`ISS-031`).
  4. `daq1/`: Catch non-`WebisError` parsing errors, fix `hhmmss(-1)`, `_needs_no_data` `\b`, `daq1/check_llm.py` judges, and `daq1/vm/partition.sh` quoting + PID file (`ISS-030`).
- **Prerequisites:** `UPG-02`.
- **Verification:** Dedicated unit tests per fixed edge case + `shellcheck` on `daq1/vm/partition.sh`.
- **Regression Risks:** Low.

---

## Priority 2 — Major Technical Improvements (Performance, Concurrency, Modularity & Eval Rigor)

### UPG-08: HTTP Pooling, Retries, O(log N) Sweeps & Replay Optimization (`ISS-018`, `ISS-020`, `ISS-032`, `ISS-036`)
- **What changes:**
  1. Pooled thread-safe `httpx.Client` + cached `SSLContext` + bounded retries (2 retries with jitter on 429/502/503/504/timeouts) + URL userinfo redaction + method allowlist in `daq2/pbeast.py` (and pooling in `daq1/webis.py`).
  2. Bounded parallel multi-series fetches (`ThreadPoolExecutor(max_workers=4)`) in multi-series tools + deduplicate `RunParams` in `daq1/server.py`.
  3. `bisect_right` in `series.value_at()` and O(N log N) weighted median (`ISS-020`).
  4. Single-pass `Store.load()`, drop redundant `points`, fix double `_updates()`, normalize/lock `store()` cache, window-aware `object_names()` in `daq2/replay.py` (`ISS-036`).
- **Prerequisites:** `UPG-02`.
- **Verification:** Micro-benchmarks comparing dense `N=5000` scans and multi-file replay load; mock HTTP connection-reuse test verifying 1 client session across N calls; retry unit tests.
- **Regression Risks:** Low–Medium (mocking in `test_pbeast.py` must reset/inject the pooled client cleanly via a `reset_client()` hook).

### UPG-09: Concurrency & Request-Scoped State Isolation (`ISS-019`)
- **What changes:**
  1. Replace global `TRACE` and shared `calls` list with `contextvars.ContextVar` / per-invocation trace collector + `OSError`-safe JSONL writer.
  2. Replace global `asyncio.Lock` in `daq2/ui.py` with `asyncio.Semaphore(4)`, add timeout + error handling to `/api/status`, and add automatic MCP subprocess crash detection & respawn.
  3. Add `threading.Lock` + TTL cache around `_fresh` in `daq2/server.py`.
- **Prerequisites:** None.
- **Verification:** Async concurrency test issuing 4 overlapping `/api/ask` requests verifying zero trace cross-contamination and parallel execution; simulated MCP child crash recovery test.
- **Regression Risks:** Medium — FastMCP stdio client multiplexing must be verified under concurrent calls (if single stdio pipe serializes tool RPCs, keep semaphore around LLM calls and serialize only the stdio RPC call itself, OR pool 2–4 MCP workers—**alternative evaluated below**).

### UPG-10: Modularize `daq2/server.py` & Consolidate Tool Schemas (`ISS-021`)
- **What changes:**
  1. Split 1,205-LOC `daq2/server.py` into `daq2/freshness.py`, `daq2/analytics.py`, and domain tool modules (`daq2/tools/state.py`, `rates.py`, `incidents.py`, `lhc.py`, `discovery.py`, `ros.py`) with a thin `server.py` wiring entrypoint.
  2. Replace `mcp.local_provider.remove_tool()` with conditional tool registration at startup.
  3. Deduplicate 4× period sweeps and 10× instant parsing; trim redundant docstring boilerplate and reconcile all 3 prompt contradictions (cutting fixed input tokens ~35–45%).
- **Prerequisites:** `UPG-05`, `UPG-07`, `UPG-08`.
- **Verification:** All 282+ DAQ-2 unit tests pass; measure total serialized MCP tool schema chars before vs after.
- **Regression Risks:** Medium — preserve public tool names (or version cleanly) so existing benchmarks and docs don't silently break.

### UPG-11: Scientific Benchmark, Judge & Plan Overhaul (`ISS-003`, `ISS-004`, `ISS-024`, `ISS-027`, `ISS-037`)
- **What changes:**
  1. Fix all 6 verified `bench/judge.py` bugs + `daq2/check_llm.py` (`PBEAST_URL`, async HTTP, `NONE` judge).
  2. Build an unconfounded equal-access `TDAQ_MEANING=off` mode (no hidden 50-segment truncation or blocked RC error read).
  3. Freeze a clean, stratified `heldout_v2` split (balanced positive `problem=True` incidents, `timeline`, UTC/CEST/DST, paraphrased phrasing, and `get_ros_at` + all 8+ uncovered tools).
  4. Upgrade `bench/run.py` with git SHA, token/cost tracking, `pass^k`, and timeout handling; reconcile `plan/*.md` and `docs/DAQ-Projects-Architecture-Guide.md`.
- **Prerequisites:** `UPG-02`, `UPG-06`, `UPG-10`.
- **Verification:** `daq2/bench/test_judge.py` passes on all adversarial judge cases; dry-run benchmark metadata verification.
- **Regression Risks:** Low; archive prior `results/*.md` as legacy baseline so historical comparisons stay transparent.

---

## Priority 3 — Product & UX Improvements

### UPG-12: Web UI Security, Accessibility & Multi-Turn Session UX (`ISS-023`)
- **What changes:**
  1. Split inline `<script>`/`<style>` into static `/static/app.js` and `/static/app.css` served with strict CSP (`default-src 'self'`, zero `'unsafe-inline'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Origin`/`Sec-Fetch-Site` CSRF guard, 32 KB body cap, and case-insensitive `Content-Type` parsing.
  2. Return structured `{answer, warnings, calls, session_id}` from `/api/ask` (replacing fragile `startsWith("[")` check so `[Check: ...]` always displays as a clear banner).
  3. Fix dark-mode button contrast (`>= 4.5:1`), add query cancel button & degraded `/api/status` banner.
  4. Add bounded multi-turn conversation history (last 6 turns per session with `"New chat"` button) in `daq2/ui.py` and both CLIs (`daq1/agent.py`, `daq2/agent.py`) so timezone/window clarifications work naturally.
- **Prerequisites:** `UPG-09`.
- **Verification:** `daq2/test_ui.py` covering CSP headers, CSRF rejection, body-size 413, `Application/JSON`, structured warning rendering, and 2-turn clarification flow; manual contrast ratio check.
- **Regression Risks:** Low.

---

## Priority 4 — Advanced Enhancements (Post-Foundation / Future WP4)

### UPG-13: Unified Multi-Server TDAQ Assistant (WP4 Routing)
- **What changes:** Namespace tools (`is_*` for DAQ-1, `pbeast_*` for DAQ-2) and introduce a lightweight unified agent entrypoint mounting both MCP servers (with progressive/intent-filtered tool loading to stay under ~4k schema tokens) so a single shifter chat seamlessly answers both `"is ATLAS running right now?"` and `"why did it stop 20 minutes ago?"`.
- **Prerequisites:** `UPG-05`, `UPG-10`, `UPG-12`.
- **Verification:** Cross-domain live+archive end-to-end tests.

---

## Phase 4 Trade-Off Analysis (Better Approaches Researched & Evaluated)

| Decision Area | Current Approach | Recommended Upgrade | Rejected Alternative & Why |
| :--- | :--- | :--- | :--- |
| **HTTP Client Pooling** | New `httpx.Client` per call | Shared thread-safe `httpx.Client` + cached `SSLContext` + bounded `ThreadPoolExecutor(4)` | Full rewrite of all 28 tools to `async def` + `httpx.AsyncClient`: high churn across 1,200 LOC and 282 sync unit tests for marginal gain over pooled sync + bounded threadpool. |
| **Web UI Concurrency** | Global `asyncio.Lock` | `ContextVar` trace isolation + `asyncio.Semaphore(4)` (serializing only stdio pipe if needed, or 2–4 MCP workers) | Moving to Redis/Celery job queue: massive infrastructure bloat for a local control-room tool serving 1–10 shifters. |
| **Grounding Verification** | Regex over raw JSON stringified tool outputs | Structured field extractor skipping metadata/URLs + strict date/sign checks | Adding a second "LLM-as-a-judge" verifier call on every turn: doubles latency and gateway quota cost while still being non-deterministic. |
| **Web UI Frontend** | Single inline `ui.html` (`'unsafe-inline'`) | Vanilla external `/app.js` + `/app.css` + strict CSP | Introducing React/Vite/npm build toolchain: unnecessary build complexity for a 150-line control-room chat page. |
| **Package Layout** | Separate `daq1/uv.lock` & `daq2/uv.lock` | Root `uv` workspace with shared `uv.lock` + `[dependency-groups]` | Merging `daq1` and `daq2` into one monolithic package: breaks independent CERN WP1/WP2/WP3 server packaging. |
