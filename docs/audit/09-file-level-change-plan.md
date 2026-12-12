# 09 — File-Level Change Plan

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Rule:** **No files have been modified yet.** This plan maps every approved upgrade (`UPG-01` – `UPG-12`, excluding deferred DevOps) to exact files, symbols, and suggested git commit checkpoints on branch `suyash`.

---

## Checkpoint 1 — P0 Security & Hygiene (`UPG-01`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `daq1/webis.py` | `_url()`, `list_servers()`, `list_objects()`, `read_object()`, `WEBIS_URL` normalization | `ISS-005` |
| `daq2/pbeast.py` | `series_id()`, new `regex_series_id()` | `ISS-006` |
| `daq2/replay.py` | `Store.read_series()` (`re.compile` `try/except re.error`, pattern guard) | `ISS-006` |
| `common/tdaq_common/keys.py` | `load_key()` line-based `.env` parser | `ISS-008` |
| `daq1/probe_llm.py` | Delete import-time `.env` parser; call `tdaq_common.keys.load_key()` in `main()` | `ISS-008` |
| `README.md`, `daq1/README.md`, `docs/DAQ-Projects-Architecture-Guide.md` | Replace hardcoded `<personal-cern-login>` with `<username>` | `ISS-027` |

## Checkpoint 2 — P0 Core Data & Temporal Correctness (`UPG-02`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `daq2/replay.py` | `Store.add_series()`, `Store.save()`, `Store.load()`, `_intervals()` (canonical interval persistence) | `ISS-001` |
| `daq2/timeline.py` | `error_events()`, `fault_events()`, `run_events()`, `beam_events()`, `state_events()`, `conclusion()` | `ISS-002`, `ISS-016` |
| `daq2/timeutil.py` | `parse()` strict ISO-8601 regex | `ISS-013` |
| `daq2/series.py` | `points()` (`OverflowError` catch), `durations()` (separate literal `"unknown"` vs gap, `1e-6` eps) | `ISS-014`, `ISS-015` |
| `daq2/pbeast.py` | `read_updates()` (`try/except`, `len(r) <= 1`, `int(t)`, `4*MAX_POINTS` truncation flag) | `ISS-015` |
| `daq2/server.py` | `get_state_durations()` (cap `hi`, trailing gap), `_add_lag()` (allowlist), `_newest()` (backward exponential lookback) | `ISS-010`, `ISS-011`, `ISS-017` |

## Checkpoint 3 — P0 Guardrail State Machine & Causal Alignment (`UPG-03`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `common/tdaq_common/checks.py` | `run_answer()`, `CONTROL`, `CAUSAL`, `APITimeoutError` handling, retry flag reset & message ordering | `ISS-012`, `ISS-028` |
| `daq2/timeline.py`, `daq2/server.py` | Align `StopWhileBeamInfo` formatting & `get_incident_timeline` instructions with `checks.py` | `ISS-012` |

## Checkpoint 4 — P1 Packaging, Env Forwarding & Test Isolation (`UPG-04`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `pyproject.toml` (new root workspace) | `[tool.uv.workspace]` members `["common", "daq1", "daq2"]` + unified root `uv.lock` | `ISS-025` |
| `common/pyproject.toml` | Add `langgraph`, `tzdata`; update `uv_build` spec | `ISS-025` |
| `daq1/pyproject.toml` | Add `tzdata`; move `pytest` to `[dependency-groups] dev` | `ISS-025` |
| `daq2/pyproject.toml` | Add `uvicorn`, `starlette`; move `pytest` to `[dependency-groups] dev` | `ISS-025` |
| `daq1/agent.py`, `daq2/agent.py` | Forward `WEBIS_TZ` and `TDAQ_SERVER_LOG` to stdio MCP server env | `ISS-025` |
| `daq2/conftest.py`, `daq2/test_replay.py`, `daq2/bench/test_judge.py` (new) | Clear `PBEAST_REPLAY`/`PBEAST_URL` in fixture; relocate 8 judge tests out of `test_replay.py` | `ISS-039` |

## Checkpoint 5 — P1 Provenance Envelope, Bridge/Servers & Guardrails (`UPG-05`, `UPG-06`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `common/tdaq_common/provenance.py` | Update `Provenance.series: str \| list[str] \| None` + `ToolEnvelope` | `ISS-022` |
| `common/tdaq_common/servers.py` | `read_only_tool()` (envelope validation, `async def` support), `cut()` (key + 32 KB byte cap, no string sentinels in `list[dict]`), `_log()` (lock + `OSError` guard) | `ISS-022`, `ISS-029` |
| `common/tdaq_common/bridge.py` | `mcp_tools()` (`r.is_error`, `structured_content is not None`, `_name` collision fix, `default=str`) | `ISS-029` |
| `common/tdaq_common/grounding.py` | Telemetry-only extraction (exclude URLs/metadata), verify dates, preserve sign, fix `NUMBER`/ISO offsets/markdown `repair_zones()` | `ISS-009` |
| `daq1/server.py`, `daq1/agent.py`, `daq2/server.py`, `daq2/agent.py`, `daq2/timeline.py` | Sanitize untrusted IS/error/LHC strings (`html.unescape` + tag strip), separate raw text from `conclusion`, namespace `read_is_object` under `"attributes"`, align envelope fields | `ISS-007`, `ISS-022` |
| `daq2/catalog.py`, `daq2/errors.py`, `common/tdaq_common/tdaq.py` | `MappingProxyType`, `run_control` consistency, `ErrorCode = Literal[...]`, `describe()` ms/aware guard | `ISS-038`, `ISS-040` |

## Checkpoint 6 — P1 Secondary Core, Simulator & DAQ-1 Fixes (`UPG-07`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `daq2/sim_pbeast.py`, `daq2/test_sim_pbeast.py` (new) | Fix right-endpoint emission, `prevInterval`/`showAllUpdates`, `ThreadingHTTPServer`, socket timeout, param/route checks, `Content-Length` | `ISS-026`, `ISS-039` |
| `daq2/timeutil.py`, `daq2/series.py`, `daq2/timeline.py` | Secondary edge fixes (`tz` whitespace/offsets, post-UTC year bounds, `to_seconds_ceil`, `_same(0,0.0)`, `NaN` filter, sorted `silent_gaps`, `flat()` scalar, `REASON` regex, `set` diffing) | `ISS-033`, `ISS-034`, `ISS-035`, `ISS-040` |
| `daq2/server.py` | Shared silent-`RUNNING` helper in 4 missing tools, numeric type guards in `get_stream_rates_at`/`get_counter_change`, `maybe_downsampled` in `_ros_metric` | `ISS-031` |
| `daq1/webis.py`, `daq1/server.py`, `daq1/agent.py`, `daq1/check_llm.py`, `daq1/vm/partition.sh` | Catch parsing errors in `webis.py`, `hhmmss(-1)`, `_needs_no_data` `\b`, judge fixes, `partition.sh` quoting + PID file | `ISS-030` |

## Checkpoint 7 — P2 Performance, Concurrency & Modularization (`UPG-08`, `UPG-09`, `UPG-10`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `daq2/pbeast.py`, `daq1/webis.py` | Cached `SSLContext`, pooled `httpx.Client` + `reset_client()`, bounded retries, URL userinfo redaction, method allowlist, HTML error cleanup | `ISS-018`, `ISS-032` |
| `daq2/series.py`, `daq2/replay.py` | `bisect_right` in `value_at()`, O(N log N) weighted median, single-pass `Store.load()`, drop redundant `points`, fix double `_updates()`, normalized/locked `store()`, window-aware `object_names()` | `ISS-020`, `ISS-036` |
| `common/tdaq_common/trace.py`, `daq2/ui.py` | `ContextVar` trace/call isolation, `asyncio.Semaphore(4)`, `/api/status` timeout + error handling, MCP child crash respawn | `ISS-019` |
| `daq2/server.py` → split into `daq2/freshness.py`, `daq2/analytics.py`, `daq2/tools/*.py` | Decompose 1,205-LOC monolith, lock `_fresh`, parallelize multi-series GETs (`ThreadPoolExecutor(4)`), slim docstrings, conditional `TDAQ_MEANING` registration, fix 3 prompt contradictions | `ISS-018`, `ISS-019`, `ISS-021` |
| `daq1/server.py` | Deduplicate `RunParams.RunParams` fetch in `get_partition_overview` | `ISS-018`, `ISS-030` |

## Checkpoint 8 — P2 Benchmark Rigor & Doc Reconciliation (`UPG-11`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `daq2/bench/judge.py`, `daq2/bench/test_judge.py` | Fix all 6 verified FP/FN bugs | `ISS-024` |
| `daq2/bench/questions.py`, `daq2/bench/cases.py`, `daq2/bench/tool_vs_key.py`, `daq2/bench/run.py`, `daq2/bench/testset.json` | Equal-access `meaning=off` baseline, stratified `heldout_v2`, positive incidents + UTC/DST + `get_ros_at`, `E8`, `pass^k` + token/git-SHA telemetry | `ISS-003`, `ISS-004`, `ISS-024` |
| `daq2/check_llm.py` | Respect `PBEAST_URL`, async HTTP, fix `check_state("NONE")` | `ISS-037` |
| `plan/analysis.md`, `plan/research-plan.md`, `plan/upgrade-plan.md`, `docs/DAQ-Projects-Architecture-Guide.md` | Reconcile status against actual code, remove dead local paths, version benchmark tables | `ISS-027` |

## Checkpoint 9 — P3 Web UI Security, A11y & Multi-Turn UX (`UPG-12`)

| File | Symbols / Sections to Modify | Issues Closed |
| :--- | :--- | :--- |
| `daq2/ui.py`, `daq2/ui.html`, `daq2/static/app.js` (new), `daq2/static/app.css` (new) | External static assets + strict CSP (no `'unsafe-inline'`), `X-Content-Type-Options`, `Referrer-Policy`, Origin/CSRF check, 32 KB body cap, case-insensitive Content-Type, structured `warnings`, WCAG >= 4.5:1 dark contrast, bounded 6-turn session history + `"New chat"` | `ISS-023` |
| `daq1/agent.py`, `daq2/agent.py` | Bounded interactive multi-turn session history in CLI loop (with `/reset` alongside `/exit`) | `ISS-023` |
