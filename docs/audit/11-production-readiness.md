# 11 — Production Readiness Assessment

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Scope Note:** This readiness verdict evaluates **application, data, security, AI, and UX readiness** for real ATLAS control-room / expert usage. Infrastructure, containerization, and CI/CD deployment readiness (Category I) is explicitly deferred per user instruction.

---

## 1. Honest Verdict: **NOT PRODUCTION-READY (Pre-Production / Prototype Stage)**

**Overall Readiness Score (Excluding Deferred DevOps): 5.5 / 10**

The project has an impressive domain foundation—its read-only MCP design, CERN CA pinning, explicit `available: false` philosophy, and 344 fast offline tests put it far ahead of typical LLM demos. **However, it is not safe to put in front of ATLAS shifters on shift today** because of verified silent data-integrity bugs (reporting crashed controllers as `"error cleared"`, negative `RUNNING` durations, silent date+offset misparses), security injection flaws (path traversal, regex injection, indirect prompt injection via `conclusion`), broken grounding guardrails, and unscientific benchmark evaluations.

---

## 2. Dimension-by-Dimension Scorecard

| Dimension | Score (1–10) | Readiness Tier | Key Blocking Evidence |
| :--- | :---: | :--- | :--- |
| **Core Architecture & Modularity** | 6.0 | Functional Prototype | Clean read-only MCP pattern, but 1,205-LOC `daq2/server.py` monolith (`ISS-021`), unused `provenance.py` (`ISS-022`), workspace lockfile drift (`ISS-025`). |
| **Data & Temporal Correctness** | 4.5 | **Blocker** | Multi-chunk replay corruption (`ISS-001`), EOV `"error cleared"` (`ISS-002`), `-1300s` `RUNNING` duration (`ISS-010`), `_add_lag` error clobbering (`ISS-011`), `"2025-10-20+02:00"` misparse (`ISS-013`), `"unknown"` state overwrite (`ISS-014`). |
| **Security Posture** | 4.5 | **Blocker** | Webis URL path traversal (`ISS-005`), regex injection/ReDoS (`ISS-006`), indirect prompt injection via verbatim `conclusion` (`ISS-007`), commented `.env` key loading (`ISS-008`), Web UI `'unsafe-inline'` CSP & missing CSRF/body cap (`ISS-023`). |
| **AI Reliability & Guardrails** | 5.0 | **Blocker** | Severe `grounding.py` false negatives (`ISS-009`), `timeline` vs `CAUSAL` contradiction (`ISS-012`), `checks.py` retry bugs (`ISS-028`), ~7.2k fixed input tokens/turn (`ISS-021`). |
| **Evaluation & Benchmark Rigor** | 3.5 | **Blocker (for research/reporting)** | Confounded `TDAQ_MEANING` ablation (`ISS-003`), leaked `heldout` & 0/20 `problem=True` in `fresh` (`ISS-004`), 6 verified `judge.py` bugs (`ISS-024`). |
| **Performance & Concurrency** | 5.0 | Needs Work | Per-request `httpx.Client` + CA disk reload + 3–13 sequential GETs (`ISS-018`), UI global `asyncio.Lock` + `_fresh`/`TRACE` races (`ISS-019`), O(N²) `value_at` sweeps (`ISS-020`). |
| **Frontend UX & Accessibility** | 5.5 | Needs Work | Single-turn flow breaks agent clarifications, `[Check:...]` warnings invisible (`startsWith("[")`), dark-mode contrast 2.18:1 (`ISS-023`). |
| **Testing & QA** | 6.5 | Good Base, Sharp Gaps | 344 fast passing offline tests, but 0% `sim_pbeast.py` coverage, env leakage in `conftest.py`, missing adversarial/EOV/concurrency tests (`ISS-039`). |
| **Documentation & Hygiene** | 5.0 | Needs Cleanup | Good root `README.md`, but severely stale `plan/*.md` & `DAQ-Projects-Architecture-Guide.md`, plus leaked `<personal-cern-login>` login (`ISS-027`). |
| **DevOps & Deployment** | *Deferred* | *Excluded per user scope* | Intentionally omitted from this audit cycle. |

---

## 3. Mandatory Blockers vs. Optional Enhancements

### Must-Fix Before Shift-Room / Expert Pilot (Mandatory — P0 & P1)
1. **All 4 Critical issues:** `ISS-001` (replay multi-chunk intervals), `ISS-002` (EOV `"error cleared"`), `ISS-003` (unconfounded ablation — mandatory before publishing any benchmark claim), `ISS-004` (clean stratified `heldout_v2` — mandatory before publishing any accuracy claim).
2. **All Security & Data-Integrity High issues:** `ISS-005` (Webis path traversal), `ISS-006` (regex injection/ReDoS), `ISS-007` (prompt injection/`conclusion` isolation), `ISS-008` (`.env` parser), `ISS-009` (grounding false negatives), `ISS-010` (negative `RUNNING` duration), `ISS-011` (`_add_lag` error clobbering), `ISS-012` (`timeline` vs `CAUSAL`), `ISS-013` (`2025-10-20+02:00`), `ISS-014` (`"unknown"` duration overwrite), `ISS-015` (`OverflowError`/update truncation), `ISS-016` (remaining `timeline.py` EOV bugs), `ISS-017` (`_newest` fragility), `ISS-023` (Web UI CSRF/CSP/warning banner/contrast), `ISS-025` (env forwarding & direct deps), `ISS-027` (scrub `<personal-cern-login>` login).

### High-Value Engineering Upgrades (Strongly Recommended — P2 & P3)
- HTTP connection pooling + retries + O(log N) `value_at` (`ISS-018`, `ISS-020`, `ISS-032`).
- `ContextVar` concurrency isolation + MCP crash recovery (`ISS-019`).
- Decomposing `daq2/server.py` + trimming ~7.2k fixed schema tokens + activating `provenance.py` (`ISS-021`, `ISS-022`).
- Multi-turn session support in Web UI & CLIs (`ISS-023`).
- Fixing `sim_pbeast.py`, `judge.py`, and secondary edge bugs (`ISS-024`, `ISS-026`, `ISS-028`–`ISS-037`).

### Optional / Future Phase (P4)
- Unified WP4 multi-server routing combining DAQ-1 (live IS) + DAQ-2 (archived P-BEAST) + future ERS/DCS tools (`UPG-13`).
- Deferred DevOps/Deployment hardening (Docker, CI/CD, production hosting) when you are ready to revisit it.

---

## 4. Realistic Path to Pilot Readiness

Because the codebase is compact (**8,190 LOC**) and already has a fast **344-test** offline suite, reaching a solid **8.5 / 10 application readiness** does **not** require a rewrite:
- **Checkpoints 1–3 (P0):** Fix all security, data-integrity, and `CAUSAL` blockers in ~3 focused commits.
- **Checkpoints 4–6 (P1):** Unify packaging/env forwarding, wire `ToolEnvelope`, harden `grounding.py`, and close secondary core/simulator bugs.
- **Checkpoints 7–9 (P2–P3):** Pool HTTP + fix concurrency, modularize `daq2/server.py`, harden Web UI + multi-turn UX, and rebuild scientifically sound benchmarks.
