# 00 — Audit Index, Executive Summary & Coverage Checklist

> **Project:** `atlas-agent` (`/home/suyash/codes/atlas-agent`)  
> **Audited Commit:** `8d27b4f` on branch `suyash`  
> **Audit Posture:** Read-only code & static audit + offline test execution (**344/344 passed**). Zero application files modified. Zero live CERN API calls executed. `daq1/.env` never inspected.  
> **Explicit Scope Deferral:** Category **I (DevOps, Deployment, Docker, CI/CD)** is deferred per user instruction. `docs/audit/` is gitignored locally.

---

## 1. Executive Summary

`atlas-agent` (**8,190 LOC** across `common/`, `daq1/`, `daq2/`) is a well-motivated read-only MCP + LangGraph assistant suite for ATLAS TDAQ shifters. Its core architectural intuition—keeping domain telemetry math in deterministic Python tools behind strictly read-only MCP boundaries—is sound.

However, deep code-level inspection and in-memory proof verification uncovered **40 verified shortcomings** (`4 Critical`, `23 High`, `10 Medium`, `3 Low`) that currently make the system **not ready for shift-room usage or scientific benchmark publication** (application readiness: **5.5 / 10**):

- **Data-Integrity Blockers:** `daq2/replay.py` corrupts held spans across multi-chunk captures (`ISS-001`); `daq2/timeline.py` reports crashed controllers' active errors as `"error cleared"` (`ISS-002`); `daq2/server.py:get_state_durations` returns **`RUNNING: -1300.0`s** across stale gaps (`ISS-010`); `_add_lag` masks real auth/network/metric errors as `not_archived_yet` (`ISS-011`); `timeutil.parse("2025-10-20+02:00", "CERN")` silently parses as 02:00 AM (`ISS-013`); `series.durations()` overwrites literal `"unknown"` state time (`ISS-014`).
- **Security Blockers:** URL path traversal in `daq1/webis.py` (`ISS-005`); regex injection & uncaught `re.error`/ReDoS in `pbeast.py`/`replay.py` (`ISS-006`); indirect prompt injection via unsanitized IS/error/LHC strings + verbatim `conclusion` (`ISS-007`); broken `.env` parser loading commented `# AIGW_API_KEY=...` (`ISS-008`); Web UI `'unsafe-inline'` CSP & missing CSRF/body cap (`ISS-023`); leaked CERN login `<personal-cern-login>` in public docs (`ISS-027`).
- **AI & Evaluation Blockers:** Severe `grounding.py` false negatives allowing fabricated dates, negative/attached-unit numbers, and URL-derived numbers to pass (`ISS-009`); direct contradiction between `get_incident_timeline` (`StopWhileBeamInfo`) and `checks.CAUSAL` (`ISS-012`); ~7.2k fixed input tokens/turn across a 1,205-LOC `daq2/server.py` monolith (`ISS-021`); confounded `TDAQ_MEANING` ablation (`ISS-003`), contaminated `heldout` split & 0/20 `problem=True` in `fresh` (`ISS-004`), and 6 verified `bench/judge.py` bugs (`ISS-024`).
- **Performance & Concurrency:** Per-request `httpx.Client` + disk `cern-ca.pem` reload + 3–13 sequential HTTP calls (`ISS-018`); global `asyncio.Lock` serializing Web UI requests + unlocked `_fresh`/`TRACE` races (`ISS-019`); O(N²) `value_at` period sweeps (`ISS-020`).

---

## 2. Deliverable Index

| # | Report | Focus |
| :---: | :--- | :--- |
| 00 | [00-audit-index-and-coverage.md](file:///home/suyash/codes/atlas-agent/docs/audit/00-audit-index-and-coverage.md) | Executive summary, navigation index, and Phase 7 audit coverage checklist |
| 01 | [01-project-understanding.md](file:///home/suyash/codes/atlas-agent/docs/audit/01-project-understanding.md) | Complete system overview, architecture diagram, end-to-end flows, dependency matrix |
| 02 | [02-architecture-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/02-architecture-assessment.md) | Modularity, coupling/cohesion, concurrency limits, WP4 extensibility |
| 03 | [03-technical-audit-report.md](file:///home/suyash/codes/atlas-agent/docs/audit/03-technical-audit-report.md) | Category-by-category technical findings (A–K; Category I deferred) |
| 04 | [04-issue-register.md](file:///home/suyash/codes/atlas-agent/docs/audit/04-issue-register.md) | Complete 40-issue prioritized register with all 10 required fields |
| 05 | [05-security-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/05-security-assessment.md) | Threat model, verified vulnerabilities, TLS/CA verification, mitigations |
| 06 | [06-performance-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/06-performance-assessment.md) | Transport, concurrency, algorithmic & LLM token bottlenecks |
| 07 | [07-ai-ml-assessment.md](file:///home/suyash/codes/atlas-agent/docs/audit/07-ai-ml-assessment.md) | Guardrails, prompts/tools, benchmark rigor, critical review of `plan/*.md` |
| 08 | [08-upgrade-roadmap.md](file:///home/suyash/codes/atlas-agent/docs/audit/08-upgrade-roadmap.md) | Priority 0–4 dependency-aware roadmap & trade-off analysis |
| 09 | [09-file-level-change-plan.md](file:///home/suyash/codes/atlas-agent/docs/audit/09-file-level-change-plan.md) | Exact file/symbol change plan grouped into 9 clean commit checkpoints |
| 10 | [10-testing-strategy.md](file:///home/suyash/codes/atlas-agent/docs/audit/10-testing-strategy.md) | Pre/post-upgrade TDD test matrix & offline verification gates |
| 11 | [11-production-readiness.md](file:///home/suyash/codes/atlas-agent/docs/audit/11-production-readiness.md) | Honest readiness scorecard & mandatory blockers vs. optional enhancements |

---

## 3. Phase 7 — Audit Coverage Checklist

### 3.1 Fully Inspected Areas
- **`common/` (15/15 files):** `pyproject.toml`, `README.md`, `tdaq_common/__init__.py`, `bridge.py`, `checks.py`, `grounding.py`, `keys.py`, `provenance.py`, `servers.py`, `tdaq.py`, `trace.py`, `tests/test_checks.py`, `test_grounding.py`, `test_servers.py`, `test_tdaq.py`.
- **`daq1/` (15/15 code/config/doc files):** `pyproject.toml`, `uv.lock` (diffed vs `daq2`), `README.md`, `webis.py`, `server.py`, `agent.py`, `check_llm.py`, `eval_agent.py`, `eval_conversation.py`, `probe_llm.py`, `test_webis.py`, `test_server.py`, `test_agent.py`, `vm/partition.sh`.
- **`daq2/` core, server, agent, UI & tests (34/34 files):** `pyproject.toml`, `uv.lock`, `README.md`, `conftest.py`, `errors.py`, `pbeast.py`, `timeutil.py`, `series.py`, `timeline.py`, `catalog.py`, `replay.py`, `sim_pbeast.py`, `server.py`, `agent.py`, `ui.py`, `ui.html`, `check_llm.py`, `check_replay.py`, `eval_agent.py`, `probe.py`, `certs/cern-ca.pem` (OpenSSL metadata verified), and all 13 `test_*.py` files.
- **`daq2/bench/` (7/7 code/data/doc files + results):** `README.md`, `cases.py`, `judge.py`, `questions.py`, `record.py`, `run.py`, `tool_vs_key.py`, `testset.json` (all 329 questions analyzed programmatically), and key reports in `daq2/bench/results/*.md`.
- **`plan/` & top-level docs:** `README.md`, `plan/analysis.md`, `plan/research-plan.md`, `plan/upgrade-plan.md`, `docs/DAQ-Projects-Architecture-Guide.md`.

### 3.2 Partially Inspected Areas (Context / Historical Logs)
- `daq1/evals/*.md` and `daq2/evals/*.md`: Historical timestamped live-eval transcripts sampled for regression context rather than line-by-line audited (immutable historical logs).
- `docs/wp1/*` and `docs/wp2/*`: Reference academic/WP research artifacts (PDF/DOCX/XLSX/HTML/MD) cross-checked against project scope and deliverables; not audited as executable code.

### 3.3 Explicitly Uninspected / Excluded Areas
- **`daq1/.env`**: Intentionally **never read** to guarantee zero secret exposure.
- **Local P-BEAST fixture directories** (outside git repo / not committed): Replay behavior audited directly from `daq2/replay.py`, `daq2/bench/record.py`, and `daq2/bench/testset.json`.
- **Live CERN endpoints** (`vm-onlsw-ai-is.cern.ch`, `vm-atlas-tdaq-cc.cern.ch`, `aigw.cern.ch`): Intentionally not queried during this offline audit.
- **Category I (DevOps / Deployment / Docker / CI-CD)** & **online CVE scan (`pip-audit`)**: Deferred per user instruction / offline posture.
- **Personal/local folders (`mydoc/`, `Report-BE-Project(1)/`)**: User's college report/notes, out of application audit scope.

### 3.4 Assumptions & Open Questions Before Implementation
1. **Multi-turn session scope (`UPG-12`):** Should `daq2/ui.py` keep bounded in-memory session history per browser tab (lost on server restart, simplest & zero DB) or persist locally? *(Roadmap recommends in-memory last-6-turn session map.)*
2. **Tool consolidation vs. backwards compatibility (`UPG-10`):** Are external scripts or teammates depending on all 28 exact DAQ-2 tool names, or can overlapping `*_at`/`*_periods` pairs be trimmed cleanly alongside `testset.json`?
3. **Checkpoint cadence:** Confirm whether you want implementation to begin with **Checkpoint 1–3 (Priority 0)** on branch `suyash`, committing and running the full offline test suite at each checkpoint.
