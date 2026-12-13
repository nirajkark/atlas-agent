# 10 — Testing Strategy

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Baseline Offline Suite:** **344 passed, 0 failed** (`common/tests`: 23, `daq1`: 39, `daq2`: 282; total runtime ~10s; 17 upstream `langsmith` `DeprecationWarning`s on Python 3.14).

---

## 1. Current Coverage Map & Verified Blind Spots

| Suite | Passing Tests | Strong Areas | Verified Blind Spots (`ISS-039` + Audit Findings) |
| :--- | :---: | :--- | :--- |
| `common/tests/` | 23 | Basic `checks.py` retry, `grounding.py` happy paths, `servers.cut()` string/list truncation, `tdaq.py` basics | No adversarial grounding tests (fabricated dates, negative/attached units, URL pollution, ISO `+01:00`); no `keys.py` comment/quote tests; no `bridge.py` `is_error`/`{}` tests; no `checks.py` sticky-flag/`APITimeoutError`/`StopWhileBeamInfo` tests; no concurrent `TRACE` tests. |
| `daq1/` | 39 | Webis happy paths, all 23 Run Status field mappings, agent refusal smoke tests | No path traversal tests (`../../`); no non-`WebisError` malformed JSON tests; no `hhmmss(-1)` or `_needs_no_data` punctuation tests; no `WEBIS_TZ`/`TDAQ_SERVER_LOG` forwarding tests; no `check_llm.py` judge unit tests. |
| `daq2/` | 282 | Core `timeutil`, `series`, `timeline`, `pbeast`, `server` happy paths & staleness basics, basic `ui.py` routes | **`sim_pbeast.py` has 0% coverage**; `conftest.py` leaks shell `PBEAST_REPLAY`/`PBEAST_URL`; `test_replay.py` mixes 8 unrelated `judge.py` tests; zero tests for 3-point multi-chunk replay, EOV `error_events`, `-1300s` `RUNNING` duration, `2025-10-20+02:00`, `"unknown"` state overwrite, microsecond `OverflowError`, regex injection/`re.error`, `_add_lag` error clobbering, UI concurrency/CSRF/CSP/body-cap. |

---

## 2. Mandatory Pre-Upgrade Regression Tests (Write Before Modifying Code)

For every Priority 0 and Priority 1 bug fix, follow **red → green TDD**: write a minimal failing unit test reproducing the exact verified proof first, then apply the fix:

1. **Security Test Matrix (`test_security.py` in `daq1/` & `daq2/`):**
   - `daq1/webis.py`: `partition="../../admin"`, `server="a/b"`, `obj="../secret"`, trailing slash on `WEBIS_URL`.
   - `daq2/pbeast.py` & `replay.py`: `partition="ATLAS|initial"`, `sid="[unclosed"`, ReDoS pattern `"(a+)+$"`, `PBEAST_URL="https://user:pass@host"` redaction in `PBeastError.source`.
   - `common/tdaq_common/keys.py`: `# AIGW_API_KEY=commented`, `AIGW_API_KEY="sk-quoted"`, `export AIGW_API_KEY=sk-exp`.
   - `daq2/ui.py`: cross-origin `Origin: https://evil.example` rejected (`403`), oversized >32 KB body rejected (`413`), CSP header contains no `'unsafe-inline'`, `X-Content-Type-Options: nosniff` present, `Content-Type: Application/JSON; charset=utf-8` accepted.
2. **Data-Integrity & Temporal Proofs (`daq2/test_replay.py`, `test_timeline.py`, `test_timeutil.py`, `test_series.py`, `test_server.py`):**
   - Multi-chunk 3-point `"RUNNING"` merge across 2 chunks followed by `save()` + `load()` + mid-span query (`ISS-001`).
   - `error_events()` on `[(0, []), (60, [["LAr: dead"]]), (90, None)]` must NOT emit `"cleared"` (`ISS-002`).
   - `fault_events()` `None -> False`, `run_events()` `498011 -> None -> 498011`, `state_events()` stale cap & pre-window stop step (`ISS-016`).
   - `get_state_durations()` with stale gap between `RUNNING` segments never returns `< 0` and checks trailing silent gap (`ISS-010`).
   - `_add_lag()` preserves `auth_required`, `timeout`, `unreachable`, `unknown_metric` without calling `_freshness()` (`ISS-011`).
   - `timeutil.parse("2025-10-20+02:00", "CERN")` raises `bad_time`; `"2000-01-01T00:30+02:00"` raises out-of-range after UTC conversion (`ISS-013`, `ISS-033`).
   - `series.durations()` with literal `"unknown"` state + unpublished gap conserves 100% of window time; `series.points()` with microsecond int raises `PBeastError("bad_response")` instead of `OverflowError`; `_same(0, 0.0) is True`; `statistics()` catches duplicate-ms dip & rejects `NaN`; `silent_gaps()` handles unsorted updates (`ISS-014`, `ISS-015`, `ISS-034`).
3. **Guardrail & Contract Proofs (`common/tests/test_grounding.py`, `test_checks.py`, `test_servers.py`):**
   - Grounding rejects fabricated date `2029-12-31`, `-99999 Hz`, `99999Hz`, `1.5e9`, `"8080 Hz"` / `"127 kHz"` against `127.0.0.1:8080` URL payload; accepts `+01:00` ISO offsets and `**01:24:05** **CET**` (`ISS-009`).
   - `checks.py`: `StopWhileBeamInfo` `"caused by LHC"` passes on `"Why did the run stop?"` while ungrounded causal speculation fails (`ISS-012`); retry flags reset; `CONTROL` rejects `disable`/`clear`/`kill`/`abort`/`shutdown` and passes `"Start by telling me..."`; `APITimeoutError` does not say `"check the VPN"` (`ISS-028`).
   - Envelope contract test iterating over all **12 DAQ-1 tools** and all **28 DAQ-2 tools** validating `ToolEnvelope` (`ISS-022`).
4. **Simulator & Concurrency Tests (`daq2/test_sim_pbeast.py`, `test_ui.py`, `test_pbeast.py`):**
   - `sim_pbeast.py`: query `08:30 CEST` inside `"RUNNING until 08:50"` succeeds via `series.value_at()`; malformed query returns 400 without dropping connection; concurrent requests don't hang (`ISS-026`).
   - `pbeast.py`: verify pooled `httpx.Client` reuses single client across 5 calls; transient `503` retries and succeeds on attempt 2 (`ISS-018`, `ISS-032`).
   - `ui.py`: 4 concurrent `/api/ask` calls run in parallel with isolated `calls`/`warnings` traces; simulated MCP child crash triggers clean respawn (`ISS-019`).
5. **Benchmark Judge Tests (`daq2/bench/test_judge.py`):**
   - All 6 verified `judge.py` bug regressions (`now` case-insensitivity & anti-hallucination, `yesno` `"no faults"`, `timeline` paired minute+keyword & negation, `why` `about_tools` loophole, `has_number(0)` timestamp exclusion, `yesno_names` all-children check) (`ISS-024`).

---

## 3. Post-Upgrade Verification Gates (Before Merging Checkpoints)

Every checkpoint commit on `suyash` must pass all 4 local offline gates (no CI required while DevOps is deferred):

```bash
# 1. Unified offline unit & integration tests (with dirty env vars injected to prove hermeticity)
PBEAST_REPLAY=/nonexistent PBEAST_URL=https://invalid.example uv run pytest common/tests daq1 daq2 -q

# 2. Shell script static verification
shellcheck daq1/vm/partition.sh   # if installed

# 3. Secret & personal-login hygiene scan
grep -rnE "sk-[A-Za-z0-9]{10,}|<personal-cern-login>" common/ daq1/ daq2/ docs/ plan/ README.md

# 4. Offline micro-benchmark sanity (dense N=5000 sweep < 50 ms; tool schema token budget check)
```

*Note on Live CERN Verification (Manual / Optional):* After completing P0–P2 offline, run a small manual smoke test over the CERN SSH tunnel (`daq1/eval_agent.py` + `daq2/check_llm.py` + 10-question replay eval on `heldout_v2`) to confirm real-world latency reduction and zero gateway regressions.
