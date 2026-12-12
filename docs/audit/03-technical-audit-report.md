# 03 — Technical Audit Report (Categories A–K)

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Baseline Verification:** 344 offline `pytest` tests passing (`common`: 23, `daq1`: 39, `daq2`: 282); zero live CERN calls executed; `daq1/.env` never inspected.  
> **Scope Deferral:** Category **I (DevOps, Deployment & Infrastructure)** is explicitly deferred per user instruction.

---

## A. Architecture & System Design
- **Verdict:** Sound read-only MCP foundation undermined by a 1,205-LOC `daq2/server.py` monolith, unused/broken `provenance.py`, global mutable singletons, and workspace dependency drift.
- **Key Findings:** `ISS-021` (monolith + tool bloat + prompt contradictions), `ISS-022` (dead `provenance.py` schema mismatch), `ISS-025` (missing direct deps, `pytest` in runtime deps, 21-package lockfile drift, env forwarding gaps), `ISS-038` (`catalog.py` `RootController` contradiction for `initial` partition & mutable globals).
- **Detail:** See [02-architecture-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/02-architecture-assessment.md).

## B. Code Quality & Engineering Standards
- **Verdict:** Clean, readable Python style with strong domain awareness, but brittle edge-case handling where raw Python exceptions (`OverflowError`, `KeyError`, `TypeError`, `re.PatternError`, `ValueError`, `OSError`) escape domain error wrappers.
- **Key Findings:**
  - **Uncaught exceptions escaping MCP tool wrappers:** `series.points()` fails to catch `OverflowError` on microsecond timestamps (`ISS-015`); `pbeast.read_updates()` has zero `try/except` around `s["datapoints"]` (`ISS-015`); `daq1/webis.py` lets `AttributeError`/`KeyError`/`TypeError`/`OverflowError` escape `read_only_tool` (`ISS-030`); `daq2/server.py` `get_stream_rates_at` & `get_counter_change` raise raw `TypeError` on non-numeric values (`ISS-031`); `replay.py` raises raw `re.PatternError`/`KeyError`/`JSONDecodeError` (`ISS-006`, `ISS-036`).
  - **Code duplication:** 4× duplicated period-sweep loop and 10× duplicated instant-parsing boilerplate in `daq2/server.py` (`ISS-021`); `.env` key loading duplicated in `common/tdaq_common/keys.py` and `daq1/probe_llm.py` (`ISS-008`).
  - **Silent data-type / math bugs:** `_same(0, 0.0) == False` splits numeric segments (`ISS-034`); `hhmmss(-1) == "-1:59:59"` (`ISS-030`); `flat("BeamDump")` splits string into 8 single characters (`ISS-035`); `servers.cut()` appends a `str` sentinel into `list[dict]`, breaking element type homogeneity (`ISS-029`).
  - **Static hygiene:** Zero `TODO`/`FIXME`/`HACK` comments across all source files; `PBeastError.code` is an untyped `str` (`ISS-040`).

## C. Backend & API Engineering (MCP Servers, HTTP Clients & Starlette API)
- **Verdict:** Good read-only contract and explicit error envelopes, but critical correctness bugs in error mapping, freshness probing, HTTP transport pooling, and API input validation.
- **Key Findings:**
  - **Error clobbering (`ISS-011`):** `daq2/server.py:_add_lag()` uses a narrow 4-code denylist, overwriting `auth_required`, `timeout`, `unreachable`, `server_error`, `too_many_objects`, `unknown_metric`, `no_active_run`, and `no_active_channels` into `reason="not_archived_yet"` whenever the query is within 14 days—and triggering additional failing HTTP calls during outages.
  - **Freshness binary search fragility (`ISS-017`):** `_newest()` aborts if `now - 60d` happens to fall in a 1-hour gap, skews days/weeks stale if an outage existed inside 60 days, and invokes `pubs(lo)` twice (risking `ValueError: max()` on empty list).
  - **Bridge & wrapper gaps (`ISS-029`):** `bridge.py` ignores `r.is_error`, mishandles empty `{}` `structured_content`, collides if any tool declares a `_name` parameter, and lacks `default=str` in JSON serialization. `servers.py` `read_only_tool` cannot wrap `async def` tools and `_log()` is unguarded against `OSError` and unlocked across threads.
  - **Starlette API (`daq2/ui.py`, `ISS-019`, `ISS-023`):** Case-sensitive/untrimmed `Content-Type` header check rejects `Application/JSON`; no request body byte limit before `await request.json()`; `/api/status` has no timeout or `try/except`; global `asyncio.Lock` serializes all concurrent `/api/ask` requests; no MCP subprocess crash recovery.
  - **Transport reliability (`ISS-018`, `ISS-032`):** Zero HTTP connection pooling, per-request disk reload of `cern-ca.pem`, zero retries on idempotent transient `GET` failures (502/503/504/429/timeouts), and `daq1/server.py:get_partition_overview` makes 6 sequential HTTP calls (fetching `RunParams.RunParams` twice).

## D. Frontend & User Experience (`daq2/ui.py`, `daq2/ui.html`, CLIs)
- **Verdict:** Minimalist, zero-build single-file HTML/JS UI is appropriately lightweight for a control-room tool, but has concrete UX, accessibility, and response-rendering defects.
- **Key Findings (`ISS-023`):**
  - **Broken warning banner detection (`daq2/ui.html:32`):** The UI checks `text.startsWith("[")` to style guardrail notices. Because `checks.py` **appends** `[Check: ...]` at the **end** of an answer, unverified/overclaim notices are rendered as normal prose, while legitimate replies starting with `[Note:...]` are misstyled.
  - **Single-turn-only UX breaks the agent's own instructions:** The system prompt tells the model to ask the operator for missing timezones or narrower windows, yet both `ui.html` and the CLI discard prior turns, so answering `"CERN"` or `"use 08:00 to 09:00"` fails as an orphan query.
  - **WCAG AA contrast failure:** Dark-mode submit button contrast measures **~2.18:1** (fails WCAG 2.1 AA minimum 4.5:1 for normal text and 3:1 for UI components).
  - **Status/loading gaps:** No abort/cancel button for 30–180s queries, no indicator when queued behind another request on the global lock, and `/api/status` failure surfaces an unhandled 500 instead of a degraded banner.

## E. Database & Data Engineering (Time-Series, Temporal Math & Replay Store)
- **Verdict:** Strong conceptual modeling of P-BEAST change-point semantics, but multiple verified mathematical and replay-fidelity bugs that directly distort operational answers.
- **Key Findings:**
  - **Multi-chunk replay corruption (`ISS-001` — Critical):** `replay.Store.add_series()` flattens chunked datapoints without persisting intervals; on reload, `_intervals()` sequentially pairs adjacent identical values, silently erasing held spans and shifting parity across unrelated runs.
  - **EOV `"error cleared"` hallucination (`ISS-002` — Critical):** `timeline.error_events()` passes `None` through `flat(None) -> []`, reporting every active error as `"cleared"` when a controller crashes/disappears.
  - **Negative `RUNNING` duration (`ISS-010` — High):** `get_state_durations()` subtracts `silent_gaps()` over an uncapped `[seg.start, next_seg.start]` span from a `MAX_STALENESS`-capped duration—verified to produce **`RUNNING: -1300.0`s** on a stale gap!
  - **Silent date+offset misparse (`ISS-013` — High):** `timeutil.parse("2025-10-20+02:00", "CERN")` bypasses `":" not in text` and Python 3.11+ `fromisoformat` treats `+` as the date-time separator, silently returning 02:00 AM CEST!
  - **Overwritten `"unknown"` state (`ISS-014` — High):** `series.durations()` overwrites literal `"unknown"` state time with gap duration, losing observed seconds, and drops real 1 ms gaps.
  - **Timeline & series edge bugs (`ISS-016`, `ISS-031`, `ISS-033`, `ISS-034`, `ISS-035`, `ISS-036`):** `fault_events()` reports `None -> False` as `"cleared"`; `run_events()` reports EOV recovery as a new run; `state_events()` ignores `MAX_STALENESS` and misses pre-window stop steps; 4 DAQ-2 tools omit silent-`RUNNING` checks; `statistics()` drops duplicate-timestamp dips and leaks `NaN`; `silent_gaps()` breaks on unsorted input; `sim_pbeast.py` omits right interval endpoints, breaking `value_at()` after 5 minutes of `RUNNING` (`ISS-026`).

## F. AI/ML/LLM Engineering
- **Verdict:** Pragmatic anti-hallucination design (read-only tools + deterministic domain math + post-answer checks), but severely undermined by grounding false negatives, contradictory guardrails, 7.2k-token tool schema bloat, and methodologically flawed benchmarks.
- **Key Findings:** `ISS-003` (confounded `TDAQ_MEANING` ablation), `ISS-004` (contaminated `heldout`, 0 `timeline` in `heldout`, only 4 `problem=True` across 329 questions), `ISS-007` (indirect prompt injection via untrusted IS/LHC strings + verbatim `conclusion`), `ISS-009` (grounding false negatives & false positives), `ISS-012` (`timeline` vs `CAUSAL` contradiction), `ISS-021` (~7.2k fixed tokens/turn & prompt contradictions), `ISS-024` (`judge.py` FPs/FNs & missing `pass^k`/token tracking), `ISS-028` (`checks.py` state-machine bugs).
- **Detail:** See [07-ai-ml-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/07-ai-ml-assessment.md).

## G. Security & Reliability
- **Verdict:** Good TLS pinning (`cern-ca.pem`, valid until Mar 29, 2032) and read-only posture, but multiple High-severity injection, secret-parsing, and web hardening flaws.
- **Key Findings:** `ISS-005` (`webis.py` URL path traversal), `ISS-006` (`pbeast.py`/`replay.py` regex injection & ReDoS), `ISS-007` (indirect prompt injection via IS/LHC/`conclusion`), `ISS-008` (broken `.env` parser loading commented keys), `ISS-023` (Web UI CSP `'unsafe-inline'`, missing security headers/CSRF/body cap), `ISS-026` (`sim_pbeast.py` single-threaded Slowloris), `ISS-027` (CERN username `<personal-cern-login>` in public docs), `ISS-030` (`partition.sh` unanchored `pkill` & unquoted IPC ref), `ISS-032` (`PBEAST_URL` basic-auth leak in `PBeastError.source`).
- **Detail:** See [05-security-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/05-security-assessment.md).

## H. Testing & Quality Assurance
- **Verdict:** Strong baseline test velocity (344 passing tests in ~10s total), but sharp blind spots around adversarial inputs, EOV/staleness/DST edge cases, concurrency, `sim_pbeast.py` (0% coverage), and fixture-env isolation.
- **Key Findings:** `ISS-039`, `ISS-024`, `ISS-037`.
- **Detail:** See [10-testing-strategy.md](file:///home/suyash/codes/atlas-agent/docs/audit/10-testing-strategy.md).

## I. DevOps, Deployment & Infrastructure
- **Status: DEFERRED PER USER SCOPE.**
- Per explicit user instruction (*"for now dont move to those devops,deployement part"*), containerization (Docker), CI/CD pipelines (GitHub Actions / GitLab CI), CERN OpenShift/VM deployment topology, production process supervision, and release automation were excluded from audit recommendations and the upgrade roadmap.
- *Factual observation only (for future reference):* The repository currently contains no `Dockerfile`, no `.github/workflows/`, no `Makefile`/task runner, and no systemd/supervisor manifests; `daq1/vm/partition.sh` is a manual CERN VM test-partition helper script (audited under reliability/security in `ISS-030`).

## J. Documentation & Developer Experience
- **Verdict:** Root `README.md` and `daq2/README.md` are clear for quick onboarding, but internal planning/architecture documents have drifted badly from actual code and contain unverified claims and leaked usernames.
- **Key Findings (`ISS-027`):**
  - `docs/DAQ-Projects-Architecture-Guide.md` still claims DAQ-2 has not started and leaks a team member's CERN username (`<personal-cern-login>`).
  - `README.md:102` and `daq1/README.md` also contain hardcoded `<personal-cern-login>` login examples despite `plan/analysis.md:118` explicitly forbidding personal CERN logins in the repository.
  - `plan/research-plan.md` and `plan/upgrade-plan.md` still say "Nothing built yet" in headers while simultaneously marking `provenance` (E2) and OpenTelemetry `traces` (E5) as complete—even though `provenance.py` is dead code (`ISS-022`) and `trace.py` is plain local JSONL, not OTel. They also reference unbuilt `getAnnotations`, local macOS temp paths (`/private/tmp/claude-501/...`), and unverified arXiv IDs.
  - `plan/analysis.md:42-48` compares benchmark scores generated on different code revisions without noting the confounds.
  - `daq1/agent.py` and `daq2/agent.py` drop `WEBIS_TZ` and `TDAQ_SERVER_LOG` when spawning MCP server subprocesses (`ISS-025`), contradicting documented env-var support.

## K. Product Quality & Completeness
- **Verdict:** Solves the core single-turn shifter query problem for ATLAS Run Status (DAQ-1) and basic P-BEAST history (DAQ-2), but falls short of reliable shift-room usage due to data-integrity edge bugs, single-turn UX, and missing WP4 integration.
- **Verified Gaps vs. CERN Deliverables:**
  1. **Single-turn interaction breaks core workflows:** Shifters cannot answer agent clarification questions (timezone, narrower window) or ask follow-ups ("what about 10 minutes earlier?") in either CLI or Web UI.
  2. **Incomplete IS & Archive coverage:** DAQ-1 implements the 23-field Run Status slice of IS (plus generic discovery), not broader IS/ERS subsystems; DAQ-2 covers 28 curated series + ROS panels + generic `get_series`, leaving `get_ros_at` and 7+ other tools completely absent from `testset.json` evaluation.
  3. **No unified live+archive routing:** Asking `daq2` about "right now" or `daq1` about "yesterday" yields a refusal requiring the shifter to manually switch tools/processes.
  4. **Operator-trust hazards:** Reporting a controller crash as `"error cleared"` (`ISS-002`), returning negative `RUNNING` duration (`ISS-010`), or withholding an incident timeline because `StopWhileBeamInfo` triggers `CAUSAL` (`ISS-012`) will rapidly erode shift-leader trust if left unfixed.
