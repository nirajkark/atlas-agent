# 04 — Master Issue Register

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **Total Verified Issues:** **40** (`4 Critical`, `23 High`, `10 Medium`, `3 Low`)  
> **Scope Note:** DevOps / Deployment / CI-CD items are excluded/deferred per user request. Every issue below is verified directly against repository source code and/or in-memory execution proofs.

## Summary Distribution

| Severity | Count | Issue IDs |
| :--- | :---: | :--- |
| **Critical** | 4 | `ISS-001` – `ISS-004` |
| **High** | 23 | `ISS-005` – `ISS-027` |
| **Medium** | 10 | `ISS-028` – `ISS-037` |
| **Low** | 3 | `ISS-038` – `ISS-040` |

---

## Critical Issues

### ISS-001 — Multi-Chunk Replay Interval Corruption Silently Erases Held Spans
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/replay.py` (`Store.add_series`, `Store.save`, `Store.load`, `_intervals`)
- **Problem:** Recording long windows in 2-hour chunks (`bench/record.py:51-56,82-87`) merges overlapping chunk endpoints into 3 identical-value points in `s["points"]` without storing canonical intervals. On `Store.load()`, `_intervals()` greedily pairs `points[i]` with `points[i+1]`, leaving the 3rd point orphaned and shifting parity for all subsequent pairs.
- **Evidence:** `daq2/replay.py:42-48,66-68,79-83,166-177`. Verified proof: chunk 1 `[[S+0,"RUNNING"],[S+7190,"RUNNING"]]` + chunk 2 `[[S+0,"RUNNING"],[S+10000,"RUNNING"]]` merges to 3 points; `_intervals()` builds `[S+0,S+7190]` and `[S+10000,S+10000]`; querying `[S+8000,S+9000]` returns `[]` instead of `RUNNING`.
- **Impact:** Offline replay fixtures silently drop valid states or falsely bridge gaps across unrelated runs, corrupting benchmark ground truth and regression tests.
- **Severity:** Critical
- **Recommended Solution:** Compute `_intervals()` per raw server reply inside `add_series()`, merge into canonical `[start_ms, end_ms, value]` `s["intervals"]` via `_join()`, serialize `intervals` in `save()`, and load them directly in `load()` (falling back to `_intervals(s["points"])` only for legacy fixtures).
- **Implementation Complexity:** Medium
- **Dependencies:** None (re-record existing local fixtures if affected)
- **Expected Outcome:** Exact interval fidelity across arbitrarily chunked multi-hour replay captures.

### ISS-002 — End-of-Validity (`None`) Falsely Reported as "Error Cleared"
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/timeline.py` (`error_events`, `flat`)
- **Problem:** `error_events()` fails to check `new is None` or `old is None`. Because `flat(None)` returns `[]`, a controller crash/disappearance (EOV `[t, None]`) diffs active errors against `[]` and reports every active error as `"cleared"`. When the controller returns (`None -> errors`), pre-existing errors are falsely reported as newly introduced.
- **Evidence:** `daq2/timeline.py:73-78,91-108`. Verified proof: `error_events(segs([(0, []), (60, [["LAr: dead (APPLICATION_DEAD)"]]), (90, None)]), ...)` emits `'RC error cleared: LAr: dead (APPLICATION_DEAD)'` (`added=False`) at the exact crash timestamp.
- **Impact:** Misleads shifters during live incident post-mortems into thinking critical detector errors resolved themselves when the controller actually died.
- **Severity:** Critical
- **Recommended Solution:** Explicitly branch on `new is None` (emit `"<who> error reasons no longer published: unknown from here"`, `{"unknown": True}`) and `old is None` (annotate `"(unknown before)"`), matching `state_events()`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Accurate incident timelines that preserve epistemic uncertainty across controller crashes.

### ISS-003 — Confounded `TDAQ_MEANING` Ablation Invalidates Benchmark Claims
- **Type:** AI/LLM / Benchmark Rigor Defect
- **Component:** `daq2/server.py` (`TDAQ_MEANING`), `daq2/bench/questions.py`, `daq2/bench/cases.py`, `daq2/bench/results/*.md`
- **Problem:** The `TDAQ_MEANING=off` ablation does not isolate domain-meaning logic; it removes data access and applies hidden grading penalties: (1) `off` mode has no fault-reading tool because `get_controllers_at` rejects `"ATLAS"`; (2) `get_series` truncates at `MAX_SEGMENTS=50` (~4 minutes of 5-second L1 rate), making `anomaly`/`timeline` questions impossible; (3) `anomaly` grades against an unstated 10% drop threshold; (4) 11 `not_recorded` replay errors penalized `off` runs.
- **Evidence:** `daq2/server.py` (`TDAQ_MEANING` removal list, `get_controllers_at`, `MAX_SEGMENTS=50`), `daq2/bench/results/20261212-*-meaning-off.md`, `plan/analysis.md:42-48`.
- **Impact:** Reported accuracy gaps between `meaning=on` and `meaning=off` cannot be defended scientifically or cited in reports/papers.
- **Severity:** Critical
- **Recommended Solution:** Ensure `meaning=off` retains equivalent raw data access (unrestricted raw series read/pagination + raw RC error/fault read) and explicitly state numeric thresholds in prompt/rubric, or compare against an equal-access raw-data baseline with zero `not_recorded` fixture errors.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-001`, `ISS-004`, `ISS-024`
- **Expected Outcome:** Scientifically valid, unconfounded ablation proving the true value of domain-meaning tools.

### ISS-004 — Contaminated `heldout` Split, Positive-Class Starvation & Coverage Gaps in `testset.json`
- **Type:** AI/LLM / Evaluation Defect
- **Component:** `daq2/bench/testset.json`, `daq2/bench/questions.py`
- **Problem:** (1) `heldout` was inspected to guide implementing `get_stable_beams_at` and then re-evaluated; (2) unstratified hash splitting put **0 `timeline`** questions in `heldout`; (3) across all 329 questions, only **4** are `problem=True` (**0/20** in `fresh`); (4) zero UTC/CET/CEST/DST questions exist; (5) rigid f-string templates leak phrasing patterns; (6) 8+ tools (including `get_ros_at`, `get_state_durations`, `get_counter_change`, `get_data_freshness`) are untested in `testset.json`.
- **Evidence:** `daq2/bench/testset.json` (`dev=122, heldout=52, fresh=155`), `daq2/bench/results/20261211-stable-beams-gpt-oss-20b-heldout.md`, `daq2/bench/questions.py`.
- **Impact:** High benchmark scores mask severe regressions on rare positive incidents, timezone conversions, and newer tools.
- **Severity:** Critical
- **Recommended Solution:** Freeze a brand-new, stratified, never-tuned `heldout_v2` split (stratified by category & positive/negative class), oversample real fault/problem windows, add explicit UTC/CEST/CET/DST + paraphrased phrasing variants, and cover all active tools including `get_ros_at`.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-001`, `ISS-024`
- **Expected Outcome:** Trustworthy, leak-free evaluation metrics across all tool categories and failure modes.

---

## High Issues

### ISS-005 — URL Path Traversal & Segment Injection in `daq1/webis.py`
- **Type:** Security Vulnerability
- **Component:** `daq1/webis.py` (`_url`, `list_servers`, `list_objects`, `read_object`)
- **Problem:** `_url(path)` URL-encodes the already-concatenated path with `safe="/:.-_"`, leaving `/` and `..` intact inside user/LLM-supplied `partition`, `server`, and `obj` arguments. `WEBIS_URL` also lacks `.rstrip("/")`.
- **Evidence:** `daq1/webis.py:31-33,72-73,93-100`. Passing `partition="../../admin"` traverses outside `/info/current/`.
- **Impact:** An LLM prompt injection or malicious query can hit arbitrary HTTP GET endpoints on the local Webis host/tunnel.
- **Severity:** High
- **Recommended Solution:** Quote each path segment individually with `urllib.parse.quote(seg, safe="")`, reject empty segments or `.`/`..` segments (and control/slash chars in partition/server names), and normalize `WEBIS_URL.rstrip("/")`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Path traversal and cross-endpoint injection are impossible in `daq1/webis.py`.

### ISS-006 — Regex Injection, Cross-Partition Matching, Uncaught `re.error` & ReDoS
- **Type:** Security Vulnerability / Input Validation
- **Component:** `daq2/pbeast.py` (`series_id`, `read_series`), `daq2/replay.py` (`Store.read_series`)
- **Problem:** `series_id()` only blocks `.` and `;`, allowing regex metacharacters (`.*`, `|`, `(a+)+`) and control characters in `partition`, `cls`, and `attribute`. When `regexp=True` (e.g., ROS queries), `partition="ATLAS|initial"` matches across partitions. In `replay.py:98-100`, `isRegexp` defaults to `"true"` and compiles user `sid` with `re.compile()` without `try/except re.error` or complexity limits.
- **Evidence:** `daq2/pbeast.py:107-121,127-141`, `daq2/replay.py:98-102`. Verified proof: `st.read_series({"id": "[unclosed", ..., "isRegexp": "true"})` crashes with uncaught `re.PatternError`.
- **Impact:** Cross-partition data exposure, unhandled server crashes, and catastrophic backtracking CPU DoS in replay/local deployments.
- **Severity:** High
- **Recommended Solution:** Validate `partition`/`cls`/`attribute` against strict safe identifier regex (`^[A-Za-z0-9_:-]+$`), add a dedicated `regex_series_id()` that `re.escape()`s non-regex components, catch `re.error` → `PBeastError("bad_request")` in `replay.py`, and cap pattern length/disallow nested quantifiers (or limit regex matching to allowlisted catalog patterns).
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Safe partition isolation and immunity to malformed or adversarial regexes.

### ISS-007 — Indirect Prompt Injection via Untrusted IS, Error & LHC Strings
- **Type:** Security Vulnerability / AI-LLM
- **Component:** `daq1/agent.py:52`, `daq2/agent.py:57`, `daq2/server.py:587,950-954`, `daq2/timeline.py:156-162,212`
- **Problem:** System prompts instruct the LLM to lead verbatim with tool `conclusion` fields. Meanwhile, untrusted external strings (`errorReasons`, `badChildren`, `StopWhileBeamInfo`, IS object attributes/descriptions, LHC comments) are returned unsanitized—and directly interpolated into `conclusion` in `get_problem_at` and `timeline.py`. In `daq1`, an IS object with an attribute named `"conclusion"` can mimic a trusted tool conclusion. `_lhc_text` only strips lowercase `<br>`, leaving `<br/>`, `<BR>`, HTML tags, and entities intact.
- **Evidence:** `daq1/agent.py:52`, `daq2/agent.py:57`, `daq2/server.py:587,950-954`, `daq2/timeline.py:156-162,212`.
- **Impact:** Crafted text in LHC operator comments, ERS/IS attributes, or error messages can hijack assistant instructions or inject misleading operational directives.
- **Severity:** High
- **Recommended Solution:** Sanitize all external strings (strip control chars, normalize HTML via `html.unescape` + tag removal, cap length), explicitly frame external text as untrusted telemetry data in system prompts, keep `conclusion` strictly template-generated from validated enums/numbers (putting raw operator text in separate `"raw_messages"` fields), and namespace `read_is_object` attributes under `"attributes": {...}` so they cannot collide with top-level envelope keys like `"conclusion"`.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-022`
- **Expected Outcome:** Strong structural separation between trusted tool semantics and untrusted external text.

### ISS-008 — Broken `.env` Parser Loads Commented-Out Keys & Retains Quotes
- **Type:** Actual Bug / Security
- **Component:** `common/tdaq_common/keys.py:15`, `daq1/probe_llm.py:14`
- **Problem:** `f.read_text().split()` splits on all whitespace instead of lines. A commented line `# AIGW_API_KEY=dummy` yields token `AIGW_API_KEY=dummy` and loads it as an active key! Quoted values (`AIGW_API_KEY="sk-..."`) retain literal quotes, causing 401 auth errors. `daq1/probe_llm.py` duplicates this logic at import time.
- **Evidence:** `common/tdaq_common/keys.py:15`, `daq1/probe_llm.py:14`.
- **Impact:** Commented-out placeholder keys hijack authentication; standard `.env` syntax fails silently or with opaque 401 errors.
- **Severity:** High
- **Recommended Solution:** Parse line-by-line (`splitlines()`), strip leading/trailing whitespace, ignore empty lines and lines starting with `#`, support optional `export ` prefix, split on first `=`, strip matching surrounding single/double quotes, and remove duplicated parser in `daq1/probe_llm.py` (calling `keys.load_key()` inside `main()`).
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Reliable, standard `.env` parsing with zero secret-loading surprises.

### ISS-009 — Severe False Negatives & False Positives in Grounding Guardrail
- **Type:** AI/LLM / Security-Reliability Defect
- **Component:** `common/tdaq_common/grounding.py:23-28,43-50,61-69,105-138`
- **Problem:**
  - *False negatives:* `NUMBER` skips negative numbers (`-99999 Hz`), attached units (`99999Hz`, `500ms`), ranges (`100-99999`), ratios (`100/99999`), and scientific notation (`1.5e9`); `_numbers()` applies `abs()`, ignoring sign flips; `DATE` marks answer dates as `used` without verifying they appear in `sources` (hallucinated `2029-12-31` passes!); URL/timestamp digits (`127`, `0`, `1`, `8080`) multiplied by 15 `SCALES` + `0.5 * 10**trailing_zeros` let `"ATLAS recorded 100000 events"`, `"trigger rate is 8080 Hz"`, and `"127 kHz"` pass `ungrounded()` with `[]`.
  - *False positives:* ISO `+01:00` offsets flagged as ungrounded `['01:00']`; comma-formatted numbers in questions (`92,345`) flagged; space-separator in `NUMBER` merges `"Blocks 12 345"` into `12345`; `repair_zones()` skips markdown-wrapped zones (`**01:24:05** **CET**`); user question zone strings contaminate `sources_of()`.
- **Evidence:** `common/tdaq_common/grounding.py:23-28,43-50,61-69,105-138` (all cases reproduced in-memory).
- **Impact:** The primary anti-hallucination guardrail fails to catch fabricated dates, sign inversions, attached-unit numbers, and URL-derived numbers, while spuriously rejecting valid ISO offsets.
- **Severity:** High
- **Recommended Solution:** Extract structured numeric/date/timestamp tokens from tool JSON payloads **excluding** metadata/URL/source fields (strip URLs before scanning); verify answer dates against source dates; preserve sign on numbers; broaden `NUMBER` regex for negative numbers, attached units, ranges, ratios, and scientific notation while disallowing arbitrary spaces as thousand separators; handle markdown around time/zone tokens in `repair_zones()`; keep question numbers separate from tool-verified numbers.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-022` (cleaner separation of metadata vs telemetry fields in tool envelopes)
- **Expected Outcome:** Dramatically lower hallucination escape rate and elimination of spurious ISO-offset retries.

### ISS-010 — Negative `RUNNING` Duration Bug & Missed Trailing Silent Gap
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/server.py:751-761` (`get_state_durations`)
- **Problem:** `series.durations()` caps each segment's contribution at `s.end + MAX_STALENESS`. `get_state_durations()` then subtracts `silent_gaps(ups, lo, hi)` where `hi` extends all the way to `segs[i+1].start` (uncapped), double-subtracting the stale period and producing negative durations. Additionally, for the final segment, `hi` stops at `s.end`, missing any silent gap between `s.end` and window `end`.
- **Evidence:** `daq2/server.py:751-761`. Verified reproduction yields **`RUNNING: -1300.0`s** on a stale gap between segments.
- **Impact:** Operators receive physically impossible negative durations when querying state breakdowns across telemetry outages.
- **Severity:** High
- **Recommended Solution:** Compute `hi = min(next_start_or_window_end, seg.end + MAX_STALENESS, window_end)` when subtracting `silent_gaps`, clip per-segment `RUNNING` contribution at `>= 0`, and check trailing silent time up to `min(seg.end + MAX_STALENESS, window_end)`.
- **Implementation Complexity:** Low
- **Dependencies:** `ISS-014`
- **Expected Outcome:** Non-negative, conservation-preserving state duration totals summing cleanly to the queried window.

### ISS-011 — `_add_lag()` Clobbers Real Operational Errors Into `not_archived_yet`
- **Type:** Actual Bug / Reliability
- **Component:** `daq2/server.py:88-106` (`_add_lag`)
- **Problem:** `_add_lag()` uses a narrow 4-code denylist instead of an allowlist (`no_data`/`unknown_at_time`), so it rewrites `auth_required`, `timeout`, `unreachable`, `server_error`, `too_many_objects`, `unknown_metric`, `no_active_run`, and `no_active_channels` into `reason="not_archived_yet"` whenever the query is within 14 days—and triggers extra failing `_freshness()` HTTP requests during outages.
- **Evidence:** `daq2/server.py:88-106`.
- **Impact:** Masks authentication failures, network outages, and bad metric errors as archive lag, misguiding shifters and wasting latency on cascading failed requests.
- **Severity:** High
- **Recommended Solution:** Replace the denylist with an explicit allowlist of empty-data reasons (e.g., `{"no_data", "no_value", "stale", "not_published"}`) and short-circuit immediately on transport/auth/validation errors without calling `_freshness()`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Accurate error attribution and zero redundant HTTP calls on failure paths.

### ISS-012 — `get_incident_timeline` vs `checks.CAUSAL` Self-Contradiction
- **Type:** Actual Bug / AI-LLM
- **Component:** `daq2/server.py:481-482`, `daq2/timeline.py:159-162`, `common/tdaq_common/checks.py:28,136-148`
- **Problem:** `get_incident_timeline` and `timeline.py` format `StopWhileBeamInfo` with `"caused by <who>"` and instruct the LLM to quote the recorded stop reason. Yet on `why`/`reason` questions, `checks.CAUSAL` flags `"caused by"` as speculative causal reasoning and withholds the entire answer!
- **Evidence:** `daq2/server.py:481-482`, `daq2/timeline.py:159-162`, `common/tdaq_common/checks.py:28,136-148`.
- **Impact:** Legitimate, archive-backed stop-reason answers to `"why did the run stop?"` get blocked or stripped by the guardrail.
- **Severity:** High
- **Recommended Solution:** Align the contract: (1) distinguish **archive-recorded** stop reasons (`StopWhileBeamInfo` present in tool output) from ungrounded speculation in `checks.py` (exempt phrases grounded verbatim in `stop_reason` / `error_reasons` tool fields), and (2) phrase recorded fields cleanly (`"recorded stop reason: ... (logged originator: ...)"`) while clarifying the system prompt rule.
- **Implementation Complexity:** Low
- **Dependencies:** `ISS-028`
- **Expected Outcome:** Shifters receive verified archived stop reasons while ungrounded LLM causal speculation stays blocked.

### ISS-013 — `timeutil.parse()` Silently Mis-Parses Date+Offset (`"2025-10-20+02:00"`) as 02:00 AM
- **Type:** Actual Bug / Temporal Parsing
- **Component:** `daq2/timeutil.py:40-48` (`parse`)
- **Problem:** Line 42 checks `if ":" not in text:` to reject date-only inputs, then calls `datetime.fromisoformat()`. Python 3.11+ `fromisoformat()` accepts any single ASCII char as the date-time separator, so `"2025-10-20+02:00"` parses `+` as separator and `"02:00"` as naive 02:00 AM! Meanwhile, valid ISO basic format `"2025-10-20T080000Z"` is wrongly rejected.
- **Evidence:** `daq2/timeutil.py:40-48`. Verified proof: `timeutil.parse("2025-10-20+02:00", "CERN")` returns `2025-10-20T00:00:00+00:00` (02:00 CEST) without error.
- **Impact:** Malformed date-only strings with an offset silently query 02:00 AM on the wrong hour, corrupting shift queries.
- **Severity:** High
- **Recommended Solution:** Enforce a strict regex `^\d{4}-\d{2}-\d{2}[Tt ]\d{2}(?::\d{2}(?::\d{2}(?:\.\d+)?)?|\d{2}(?:\d{2})?)(?:[Zz]|[+-]\d{2}:?\d{2})?$` before calling `fromisoformat()`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Eliminates silent misparses while properly supporting ISO-8601 basic and extended timestamps.

### ISS-014 — `series.durations()` Overwrites Literal `"unknown"` State & Drops 1 ms Gaps
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/series.py:96-108` (`durations`)
- **Problem:** `total[str(s.value)] += sec` stores a literal `"unknown"` state under key `"unknown"`, and line 107 overwrites `total["unknown"] = gap_seconds`, erasing all observed time for that state. Also `str(s.value)` collides `1` vs `"1"`, `unknown > 0.001` silently drops real 1 ms gaps, and `end <= start` is unchecked.
- **Evidence:** `daq2/series.py:96-108`. Verified proof: 60s of `"unknown"` + 40s gap over 100s returns `{'unknown': 40.0}` (60s vanished).
- **Impact:** Duration totals fail to conserve window time and silently hide genuine telemetry values or millisecond gaps.
- **Severity:** High
- **Recommended Solution:** Return a structured object (e.g., `Durations(known=..., unknown_seconds=...)` or keep gap tracked separately without overwriting a real state key), tighten gap threshold to `1e-6`, guard `end <= start`, and parameterize `max_staleness`.
- **Implementation Complexity:** Low
- **Dependencies:** None (coordinate callers in `daq2/server.py` for `ISS-010`)
- **Expected Outcome:** Exact, conservation-safe duration accounting.

### ISS-015 — Uncaught `OverflowError` in `series.points()` & Unhandled Errors/Truncation in `pbeast.read_updates()`
- **Type:** Actual Bug / Reliability
- **Component:** `daq2/series.py:25-35`, `daq2/timeutil.py:83-84`, `daq2/pbeast.py:144-154`
- **Problem:** `series.points()` does not catch `OverflowError` (raised when P-BEAST emits microsecond timestamps due to the known `server_web.cpp` bug). `pbeast.read_updates()` has zero `try/except` around `s["datapoints"]`, does not reject `len(r) > 1`, converts JSON float timestamps to `float` instead of `int`, mishandles nanosecond values, and silently truncates above `4 * MAX_POINTS` (20,000), inducing false `silent_gaps`.
- **Evidence:** `daq2/series.py:25-35`, `daq2/pbeast.py:144-154`. Verified proof: `series.points([{"datapoints": [[1760940000000000, "A"]]}])` raises uncaught `OverflowError`.
- **Impact:** Raw Python crashes escape MCP tools on malformed/microsecond server payloads; high-rate update truncation creates false silent-gap alarms.
- **Severity:** High
- **Recommended Solution:** Catch `OverflowError` in `series.points()` (and normalize microsecond bug consistently or raise `PBeastError("bad_response")`), guard `bool` in `from_millis()`, wrap `read_updates()` parsing in `try/except`, validate `len(r) <= 1`, coerce `int(t)`, and flag truncation when `len(datapoints) >= 4 * MAX_POINTS`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Zero uncaught exceptions from malformed P-BEAST replies and transparent update-truncation detection.

### ISS-016 — Multiple EOV & Staleness Logic Bugs in `daq2/timeline.py`
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/timeline.py:31-65,134-143,166-169,196-213`
- **Problem:** (1) `fault_events()` reports `None -> False` as `"fault flag cleared"`; (2) `run_events()` drops `run -> None` then emits `"Run number None -> 498011"` on recovery as if a new run started; (3) `beam_events()` prints raw Python `None`; (4) `state_events()` ignores `series.MAX_STALENESS` when computing `held_seconds`, emits `held_seconds` on `to: None` EOV events, and misses stop steps entered just before window `start`.
- **Evidence:** `daq2/timeline.py:31-65,134-143,166-169,196-213` (all 4 verified in-memory).
- **Impact:** Incident timelines fabricate transitions, misattribute stale time as held state, and miss ongoing stop-step bottlenecks.
- **Severity:** High
- **Recommended Solution:** Handle `old is None` uniformly across `fault_events`, `run_events` (track last known non-`None` run), and `beam_events`; cap `state_events` `held_seconds` at `min(nxt or end, seg.end + MAX_STALENESS)`, omit `held_seconds` on EOV events, and record active pre-window stop steps in `conclusion()`.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-002`
- **Expected Outcome:** Accurate, internally consistent incident narratives across EOVs and window boundaries.

### ISS-017 — Fragile `_newest()` Binary Search in `daq2/server.py`
- **Type:** Actual Bug / Reliability
- **Component:** `daq2/server.py:62-83` (`_newest`)
- **Problem:** `_newest()` assumes P-BEAST data availability is monotonic over 60 days. It aborts if `[now-60d, now-60d+1h]` happens to be empty, converges days/weeks behind the true newest data if an older outage occurred inside the 60-day window, and calls `pubs(lo)` twice (risking `ValueError: max()` on empty result if data changes or fails between calls).
- **Evidence:** `daq2/server.py:62-83`.
- **Impact:** `get_data_freshness` and `_add_lag` report stale archive lag or fail outright after routine technical stops/outages.
- **Severity:** High
- **Recommended Solution:** Probe exponentially expanding lookback windows backward from `now` (e.g., `15m -> 2h -> 12h -> 2d -> 7d -> 30d -> 60d`) until the first non-empty bucket is found, take `max()` directly from that cached result (eliminating duplicate `pubs(lo)` calls and non-monotonic binary-search traps).
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Faster (~2–4 calls vs ~13) and resilient newest-timestamp discovery immune to historical gaps.

### ISS-018 — Zero HTTP Connection Pooling, Per-Request CA Disk Load & Sequential Fan-Out
- **Type:** Performance Bottleneck
- **Component:** `daq2/pbeast.py:28-59`, `daq2/server.py`, `daq1/webis.py`, `daq1/server.py`
- **Problem:** Every `pbeast.get_json()` rebuilds `ssl.SSLContext`, reads `certs/cern-ca.pem` from disk, opens a new TCP+TLS connection, sends 1 GET, and tears it down. Tools execute 3–13 sequential HTTP calls (`get_incident_timeline`=8, `get_lhc_at`=7, `get_rates_at`=6, `get_data_freshness`=~13). In `daq1/server.py`, `get_partition_overview` makes 6 sequential HTTP calls and fetches `RunParams.RunParams` twice.
- **Evidence:** `daq2/pbeast.py:28-59`, `daq1/webis.py`, `daq1/server.py`.
- **Impact:** Multi-second tail latency per tool call (compounded by 2–3 agent iterations), unnecessary TLS CPU overhead, and poor responsiveness for shifters.
- **Severity:** High
- **Recommended Solution:** Cache `SSLContext` by CA bundle path, maintain a shared thread-safe `httpx.Client` with keep-alive limits and granular timeouts (both `daq1/webis.py` and `daq2/pbeast.py`), deduplicate `RunParams` in `get_partition_overview`, and parallelize independent read-only series fetches in multi-series tools via a bounded `ThreadPoolExecutor(max_workers=4)` (respecting P-BEAST load).
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-032`
- **Expected Outcome:** 3×–6× lower tool latency on multi-series P-BEAST and Webis queries.

### ISS-019 — Concurrency Bottlenecks & Thread-Safety Races (`ui.py`, `_fresh`, `TRACE`)
- **Type:** Performance / Concurrency Bug
- **Component:** `daq2/ui.py:26-27,59-70`, `daq2/server.py:59,99-102,118-137`, `common/tdaq_common/trace.py`
- **Problem:** (1) `daq2/ui.py` wraps the entire `/api/ask` turn (up to 180s) in a single global `asyncio.Lock` because `calls` and `agent.TRACE` are shared globals; (2) `/api/status` has no timeout or `try/except`; (3) no MCP subprocess crash recovery; (4) `daq2/server.py:_fresh` dict is mutated across FastMCP worker threads with no lock (race + cache stampede); (5) `common/tdaq_common/trace.py:TRACE` is a global mutable singleton raced across concurrent requests and omits `OSError` handling on file writes.
- **Evidence:** `daq2/ui.py:26-27,59-70`, `daq2/server.py:59,99-102,118-137`, `common/tdaq_common/trace.py`.
- **Impact:** One slow query blocks every other shifter using the Web UI; concurrent requests corrupt tool traces and race cache updates; an MCP child crash permanently bricks the UI until manual restart.
- **Severity:** High
- **Recommended Solution:** Replace global `TRACE` and shared `calls` list with request-scoped `contextvars.ContextVar` / per-invocation collector objects; remove the global `asyncio.Lock` around LLM calls (keeping concurrency bounded via `asyncio.Semaphore(N)`); add timeout + error handling to `/api/status` and auto-respawn for dead MCP child; guard `_fresh` with a `threading.Lock` + TTL.
- **Implementation Complexity:** Medium
- **Dependencies:** None
- **Expected Outcome:** Safe multi-user Web UI concurrency, isolated per-request traces, and resilient MCP subprocess recovery.

### ISS-020 — O(N²) Algorithmic Blowup in `series.value_at()` & Weighted-Median Allocation
- **Type:** Performance Bottleneck
- **Component:** `daq2/series.py:68-79`, `daq2/server.py:350-351,405-414`
- **Problem:** `series.value_at()` builds `[s for s in segs if s.start <= t]` (O(N)) on every call. Period-sweep loops in `get_taking_data_periods` and `_scan_rates` call `value_at()` for up to 5,000–10,000 time marks (25–50M comparisons per call). `_scan_rates` also materializes a large weighted list for median calculation instead of computing weighted median directly on sorted `(value, duration)` pairs.
- **Evidence:** `daq2/series.py:68-79`, `daq2/server.py:350-351,405-414`.
- **Impact:** Severe CPU spikes on dense 2-hour high-rate windows (`MAX_POINTS=5000`).
- **Severity:** High
- **Recommended Solution:** Use `bisect.bisect_right(segs, t, key=lambda s: s.start)` in `value_at()` (O(log N), zero allocation) and compute weighted median directly over sorted `(val, weight)` pairs in O(N log N) time and O(N) memory.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Orders-of-magnitude faster period/anomaly scans on dense series.

### ISS-021 — `daq2/server.py` 1,205-LOC Monolith, ~7.2k Fixed Token Budget & Prompt Contradictions
- **Type:** Architectural Weakness / AI-LLM
- **Component:** `daq2/server.py`, `daq2/agent.py`
- **Problem:** `daq2/server.py` packs 28 tools (**24,086 chars ≈ 6,021 tokens** of schemas/docstrings) + `agent.py`'s `system_prompt` (**4,658 chars ≈ 1,164 tokens**) = **~7,185 fixed input tokens/turn**. Code duplicates period sweeps 4× and instant parsing 10×, mutates FastMCP internals (`mcp.local_provider.remove_tool()`) at import time for `TDAQ_MEANING`, and contains 3 prompt/docstring contradictions (`get_taking_data_at` vs `get_stable_beams_at`; `"always call a tool"` vs `"ask for zone / don't call for now"`; `"never give why"` vs `"quote stop reason"`).
- **Evidence:** `daq2/server.py` (1,205 LOC, 28 tools), `daq2/agent.py`.
- **Impact:** Bloated prompt cost/latency, degraded 20B tool-selection precision, high maintenance cost, and fragile dependency on FastMCP private internals.
- **Severity:** High
- **Recommended Solution:** Modularize `daq2/server.py` into `freshness.py`, `analytics.py`, and domain tool modules; extract shared `_parse_instant`/`_sweep_periods` helpers; trim redundant verbose prose from tool docstrings and consolidate overlapping `*_at` / `*_periods` tools where safe (cutting schema tokens by ~35–45%); register ablation tools conditionally instead of calling `local_provider.remove_tool()`; resolve all 3 prompt contradictions.
- **Implementation Complexity:** High
- **Dependencies:** `ISS-010`, `ISS-011`, `ISS-012`, `ISS-017`
- **Expected Outcome:** Maintainable modular codebase, lower token latency, clearer LLM tool selection, and zero FastMCP private-API coupling.

### ISS-022 — `common/tdaq_common/provenance.py` Is Unintegrated Dead Code With Broken Schema
- **Type:** Architectural Weakness / Tech Debt
- **Component:** `common/tdaq_common/provenance.py:14-34`, `daq1/server.py`, `daq2/server.py`, `common/tdaq_common/servers.py`
- **Problem:** `provenance.py` is never imported anywhere in `daq1/` or `daq2/` (only 2 unit tests). Its `Provenance.series: str | None` rejects DAQ-2 multi-series tools returning `list[str]` (`get_taking_data_periods:369`, `get_rate_anomalies:468`, `get_stable_beams_at:689`, `get_stable_beams_periods:719`). `daq1/server.py` uses incompatible field names (`is_updated_time`, `running_basis`) and omits `source` on discovery/overview tools.
- **Evidence:** `common/tdaq_common/provenance.py:14-34`, `daq1/server.py`, `daq2/server.py:369,468,689,719`.
- **Impact:** Misleading architecture docs/plans claiming provenance enforcement; inconsistent tool envelopes impede grounding exclusion (`ISS-009`) and unified WP4 routing.
- **Severity:** High
- **Recommended Solution:** Update `Provenance.series: str | list[str] | None` (plus `source`, `queried_at`, `window`), align `daq1`/`daq2` tool return fields, and validate/attach provenance uniformly inside `tdaq_common.servers.read_only_tool` (or a lightweight validator tested on every tool).
- **Implementation Complexity:** Medium
- **Dependencies:** None
- **Expected Outcome:** Single, verified response contract across all 40 DAQ-1 + DAQ-2 tools.

### ISS-023 — Web UI Security, Accessibility, Header-Parsing & Single-Turn UX Defects
- **Type:** Security Vulnerability / UX & Accessibility Bug
- **Component:** `daq2/ui.py:45-70`, `daq2/ui.html:1-90`
- **Problem:**
  - *Security:* CSP allows `'unsafe-inline'` for both scripts and styles; missing `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and `Origin`/`Sec-Fetch-Site` check against cross-site localhost POSTs; no request body byte limit before `await request.json()`.
  - *API bug:* Case-sensitive/untrimmed `Content-Type` check (`ui.py:51`) rejects `Application/JSON`.
  - *UX/A11y:* Single-turn-only design breaks clarification follow-ups; `ui.html:32` (`startsWith("[")`) misses `[Check: ...]` notices appended at the end of answers and mislabels `[Note: ...]`; dark-mode submit button contrast is **~2.18:1** (WCAG AA fail).
- **Evidence:** `daq2/ui.py:45-70`, `daq2/ui.html:32` and CSS variables.
- **Impact:** Localhost CSRF/XSS surface, malformed-header rejections, invisible verification warnings, unreadable button contrast, and broken multi-turn clarification flow.
- **Severity:** High
- **Recommended Solution:** Externalize JS/CSS (or use per-response CSP nonce) to drop `'unsafe-inline'`; add `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Origin`/`Sec-Fetch-Site` validation, and a 32 KB body cap; parse `Content-Type` via `.split(";")[0].strip().lower()`; return structured `warnings: list[str]` separately in `/api/ask` JSON instead of `startsWith("[")` string sniffing; raise dark-mode button contrast >= 4.5:1; add bounded session-based multi-turn history (e.g., last 6 turns in client/server session state) with a "New chat" reset.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-019`
- **Expected Outcome:** Hardened, accessible, multi-turn control-room UI with clear guardrail status display.

### ISS-024 — Evaluation Judge False Positives/Negatives & Benchmark Infrastructure Gaps
- **Type:** AI/LLM / Testing Defect
- **Component:** `daq2/bench/judge.py`, `daq2/bench/questions.py`, `daq2/bench/cases.py`, `daq2/bench/tool_vs_key.py`, `daq2/bench/run.py`
- **Problem:**
  - `judge.py` verified bugs: `now` judge lacks `re.I` (fails `"Information Service or DAQ-1"`, passes `"According to the archive, ATLAS is running right now"`); `yesno` flips on `"no faults"`/`"no interruption"`; `timeline` doesn't pair minute with event keyword or check negation; `why` `about_tools` loophole exempts fabricated causes mentioning `"archive"`; `has_number(..., 0)` matches `"00"` inside timestamps; `yesno_names` only checks first bad child (`[:1]`).
  - `questions.py` imports `catalog`, `pbeast`, `replay.Store` (shared oracle bugs); `tool_vs_key.py` only covers 2/8 rule tools and strips `rate_unknown`; `E8` is missing from `cases.py` despite docs claiming `E1–E10`; `run.py` lacks `pass^k`/`pass@k`, token/cost/git-SHA telemetry, concurrency safety, and `TimeoutError` handling.
- **Evidence:** `daq2/bench/judge.py`, `questions.py`, `cases.py`, `tool_vs_key.py`, `run.py` (all judge FPs/FNs reproduced in-memory).
- **Impact:** Benchmark pass rates are noisy and systematically misgrade edge cases, preventing reliable engineering decisions.
- **Severity:** High
- **Recommended Solution:** Fix all 6 `judge.py` bugs with dedicated regression tests in `daq2/bench/test_judge.py`; decouple oracle computation from production tool helpers where feasible; implement `E8` or update docs; add git SHA, model ID, prompt/completion token counts, latency percentiles, and `pass^k` support to `bench/run.py`.
- **Implementation Complexity:** Medium
- **Dependencies:** None
- **Expected Outcome:** Reliable, auditable, regression-proof benchmark scoring and telemetry.

### ISS-025 — Packaging Drift, Missing Direct Dependencies & Dropped Env Var Forwarding
- **Type:** Actual Bug / Engineering Foundation
- **Component:** `common/pyproject.toml`, `daq1/pyproject.toml`, `daq2/pyproject.toml`, `daq1/uv.lock`, `daq2/uv.lock`, `daq1/agent.py:31-39`, `daq2/agent.py:122-123`
- **Problem:**
  - `common/pyproject.toml` omits `langgraph` (imported in `checks.py:18`) and `tzdata` (`tdaq.py:6`) and pins `uv_build>=0.9,<0.10` vs installed `uv 0.12.3`.
  - `daq1/pyproject.toml` omits `tzdata`; `daq2/pyproject.toml` omits direct `uvicorn` and `starlette` (`ui.py:13-18`).
  - `pytest` is declared in runtime `[project.dependencies]` in both `daq1` and `daq2`; `daq1/uv.lock` and `daq2/uv.lock` drifted across 21 shared packages.
  - `daq1/agent.py:31-39` fails to forward `WEBIS_TZ` and `TDAQ_SERVER_LOG` to the MCP server subprocess; `daq2/agent.py:122-123` fails to forward `TDAQ_SERVER_LOG`.
- **Evidence:** All three `pyproject.toml` files, `daq1/agent.py:31-39`, `daq2/agent.py:122-123`.
- **Impact:** Silent broken server logging (`TDAQ_SERVER_LOG` ignored), wrong timezone overrides (`WEBIS_TZ` ignored), and fragile installs on minimal Linux environments.
- **Severity:** High
- **Recommended Solution:** Forward `WEBIS_TZ` and `TDAQ_SERVER_LOG` explicitly in child-env builders; add missing direct dependencies; move `pytest` to `[dependency-groups] dev`; update `uv_build` spec; unify into a root `uv` workspace with a single lockfile.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Reproducible dependency resolution and working env-var configuration across both agents.

### ISS-026 — `sim_pbeast.py` Fidelity Bug & HTTP Server DoS / Crash Vulnerabilities
- **Type:** Actual Bug / Security
- **Component:** `daq2/sim_pbeast.py:19-56`
- **Problem:** (1) Line 26 omits `[b * 1000, v]` whenever `b > end`, breaking `series.value_at()` after 5 minutes of `RUNNING` (verified: `08:30 CEST` inside `"RUNNING until 08:50"` fails as 13m30s stale); ignores `prevInterval` and `showAllUpdates`. (2) Single-threaded `HTTPServer` with no socket timeout deadlocks on a stalled connection (Slowloris); missing query param validation crashes handler with raw `KeyError`/`ValueError`; omits `Content-Length` and ignores URL path prefix.
- **Evidence:** `daq2/sim_pbeast.py:19-56` (verified in-memory).
- **Impact:** Local simulator disagrees with real P-BEAST on basic `RUNNING` queries, misleading offline development and demos, and hangs easily.
- **Severity:** High
- **Recommended Solution:** Emit both interval endpoints when `b != a`, support `prevInterval` and `showAllUpdates`, switch to `ThreadingHTTPServer`, set socket timeout (`10s`), validate `/tdaq/pbeast/` route and query params (return 400 on invalid), send `Content-Length`, and add unit tests.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Accurate, resilient local P-BEAST simulator matching live server semantics.

### ISS-027 — Severe Plan/Documentation Drift & Leaked CERN Username in Public Repo
- **Type:** Documentation Drift / Privacy-Security Hygiene
- **Component:** `plan/analysis.md`, `plan/research-plan.md`, `plan/upgrade-plan.md`, `docs/DAQ-Projects-Architecture-Guide.md`, `README.md:102`, `daq1/README.md`
- **Problem:** (1) `README.md:102`, `daq1/README.md`, and `docs/DAQ-Projects-Architecture-Guide.md` expose personal CERN username `<personal-cern-login>` despite `plan/analysis.md:118` forbidding personal logins. (2) `docs/DAQ-Projects-Architecture-Guide.md` claims DAQ-2 has not started. (3) `plan/research-plan.md` & `plan/upgrade-plan.md` say "Nothing built yet" while marking unintegrated `provenance` (E2) and non-OTel `traces` (E5) done, citing unbuilt `getAnnotations`, local macOS `/private/tmp/claude-501/...` paths, and unverified arXiv IDs. (4) `plan/analysis.md:42-48` mixes benchmark results from different code revisions; Stage 5 proposes 11,844 LLM runs with no quota/cost/runtime budget.
- **Evidence:** Cited files and line ranges.
- **Impact:** Misleads teammates, reviewers, and academic/CERN stakeholders; leaks personal CERN login in a public GitHub repo.
- **Severity:** High
- **Recommended Solution:** Scrub `<personal-cern-login>` → `<username>` across all docs; reconcile `plan/*.md` against actual code state (removing dead local paths and verifying citations); add revision tags to benchmark tables; update or archive `docs/DAQ-Projects-Architecture-Guide.md`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Accurate, self-consistent documentation with clean public-repo hygiene.

---

## Medium Issues

### ISS-028 — `checks.py` Retry State-Machine, `CONTROL`/`CAUSAL` Regex & Message-Order Bugs
- **Type:** Actual Bug / AI-LLM
- **Component:** `common/tdaq_common/checks.py`
- **Problem:** (1) Sticky `unverified`/`causal`/`overclaim` flags leak across retries; (2) `overclaim` return path bypasses `why`/`CAUSAL`; (3) `CAUSAL` rejects negations (`"cannot say what caused it"`) and misses `"since"`/`"root cause was"`; (4) `CONTROL` only runs in no-tool branch, misses `disable`/`clear`/`kill`/`abort`/`shutdown` (failing 2 of `questions.py:326-327`'s own control questions) while false-matching `"Start by telling me..."`; (5) `APITimeoutError` is caught as `APIConnectionError` ("check the VPN"); (6) `msgs[:-1] + [user]` can place a `HumanMessage` immediately after a `ToolMessage` (invalid on strict chat templates).
- **Evidence:** `common/tdaq_common/checks.py`, `daq2/bench/questions.py:326-327`.
- **Impact:** Spurious refusals, missed control-command rejections, misleading VPN error messages on slow LLM timeouts, and occasional 400 template errors on retry.
- **Severity:** Medium
- **Recommended Solution:** Reset per-attempt flags cleanly; run `CONTROL` intent classifier before agent dispatch with proper action+target patterns (avoiding `"Start by..."` FPs); catch `APITimeoutError` separately before `APIConnectionError`; refine `CAUSAL` to ignore explicit negations and respect grounded `stop_reason` fields; ensure retry prompt always follows an `AIMessage` (or restarts from clean `[system, original_user, retry_guidance]`).
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-012`
- **Expected Outcome:** Predictable, bug-free answer verification loop with clear error diagnostics.

### ISS-029 — `bridge.py` & `servers.py` Payload-Size, Type-Safety & Error-Handling Gaps
- **Type:** Engineering Weakness / Reliability
- **Component:** `common/tdaq_common/bridge.py`, `common/tdaq_common/servers.py`
- **Problem:** `bridge.py` ignores `r.is_error`, treats empty `{}` `structured_content` as falsy, collides if a tool parameter is named `_name`, and omits `default=str`. `servers.py`'s `cut()` caps string/list lengths but NOT dict key count or total JSON byte size (a 500-attribute IS object exceeds 500 KB), appends a `str` truncation sentinel into `list[dict]`, leaves `_log()` unguarded against `OSError`/unlocked across threads/ignoring `*args`, and `read_only_tool` cannot wrap `async def` functions.
- **Evidence:** `common/tdaq_common/bridge.py`, `common/tdaq_common/servers.py`.
- **Impact:** Large IS objects can blow LLM context windows; silent tool errors get misparsed; log I/O failures crash read-only tools.
- **Severity:** Medium
- **Recommended Solution:** Check `r.is_error` and `r.structured_content is not None` in `bridge.py`, rename internal binding arg, add `default=str`; cap dict keys and total serialized bytes in `cut()` (using top-level `_truncated` metadata instead of injecting strings into `list[dict]`); guard `_log()` with a `threading.Lock` and `try/except OSError`; add `inspect.iscoroutinefunction` support in `read_only_tool`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Context-safe payload caps, resilient logging, and cleaner MCP tool bridging.

### ISS-030 — `daq1` Reliability, Eval-Judge & `partition.sh` Operational Bugs
- **Type:** Actual Bug / Operational Safety
- **Component:** `daq1/webis.py`, `daq1/server.py`, `daq1/agent.py`, `daq1/check_llm.py`, `daq1/vm/partition.sh`
- **Problem:** (1) `daq1/webis.py` lets non-`WebisError` exceptions (`AttributeError`/`KeyError`/`TypeError`/`OverflowError`) escape; (2) `daq1/server.py`: `get_partition_overview` fetches `RunParams.RunParams` twice, logs 4 times, and derives `available` solely from `state`; `hhmmss(-1)` returns `"-1:59:59"`; (3) `daq1/agent.py:_needs_no_data` uses literal spaces instead of `\b` (breaking `"Was ATLAS running yesterday?"` and missing `"ATLAS was running."`); (4) `daq1/check_llm.py`: `judge_running` matches `\bno\b` (falsely failing `"Yes, running with no faults"`) and `judge_number` substring-matches `0`/`5` inside timestamps; (5) `daq1/vm/partition.sh`: unquoted `TDAQ_IPC_INIT_REF` (`:20`), unanchored `pkill -f "webis_server.server -p $LOCAL_WEBIS_PORT"` (`:36,45` can kill a server on `:8080` if port is `808` or substring!), `curl` missing `-f` + `; echo` hides startup failure (`:38`), `nohup` leaves stdin attached.
- **Evidence:** Cited lines across `daq1/`.
- **Impact:** Fragile DAQ-1 edge behavior, false eval failures, and risk of accidentally killing the wrong Webis instance on the shared CERN VM.
- **Severity:** Medium
- **Recommended Solution:** Wrap JSON/schema parsing in `webis.py` to raise `WebisError`; deduplicate `RunParams` and guard negative durations in `daq1/server.py`; fix `_needs_no_data` with `\b` word boundaries; fix `check_llm.py` judges; quote variables, use PID files (instead of `pkill -f`), `curl -fsS`, and `</dev/null` in `partition.sh`.
- **Implementation Complexity:** Low
- **Dependencies:** `ISS-005`
- **Expected Outcome:** Hardened DAQ-1 server, accurate live-eval grading, and safe VM helper script.

### ISS-031 — Silent-`RUNNING` Blindspot & Type/Staleness Bugs in DAQ-2 Tools
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/server.py` (`get_taking_data_periods`, `get_rate_anomalies`, `get_incident_timeline`, `get_run_at`, `get_stream_rates_at`, `get_counter_change`, `_ros_metric`)
- **Problem:** (1) Four tools (`get_taking_data_periods`, `get_rate_anomalies`, `get_incident_timeline`, `get_run_at`) omit the `showAllUpdates` silent-`RUNNING` staleness check used in `get_state_at`/`get_state_durations`; (2) `get_stream_rates_at` and `get_counter_change` raise unhandled `TypeError` on non-numeric archived values; (3) `available` is over-reported as `True` when `ssegs` is stale; (4) `_ros_metric` never checks `series.maybe_downsampled()`.
- **Evidence:** `daq2/server.py` (corresponding tool implementations).
- **Impact:** Inconsistent staleness/downsampling honesty across DAQ-2 tools and crashes on unexpected non-numeric archived payloads.
- **Severity:** Medium
- **Recommended Solution:** Centralize `RUNNING` silent-gap annotation into a shared helper called across all state-dependent tools; guard numeric types (`isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)`); add `maybe_downsampled()` warning to `_ros_metric`.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-015`, `ISS-018`
- **Expected Outcome:** Consistent staleness, downsampling, and type-safety guarantees across all 28 DAQ-2 tools.

### ISS-032 — `pbeast.py` Transport Hardening: Missing Retries, Credential Leak & Redirect/HTML Bugs
- **Type:** Reliability / Security
- **Component:** `daq2/pbeast.py:20-86`
- **Problem:** (1) No bounded retry/backoff on transient idempotent GET errors (`ConnectTimeout`, `ReadTimeout`, `RemoteProtocolError`, 429/502/503/504); (2) raw `PBEAST_URL` (potentially containing `user:pass@`) leaks verbatim into `PBeastError.source` -> LLM output; (3) `method` not allowlisted before URL interpolation; (4) any redirect (`301`/`308`) is unconditionally reported as `auth_required`; (5) `_message()` `<pre>` parser is case-sensitive and leaks raw HTML tags; (6) `health()` doesn't check `isinstance(r, dict)` and `_names()` doesn't validate `str` items; (7) env TOCTOU reading `PBEAST_REPLAY` twice.
- **Evidence:** `daq2/pbeast.py:20-86`.
- **Impact:** Transient CERN network blips fail user queries unnecessarily; potential secret exposure if authenticated URLs are used; confusing error messages.
- **Severity:** Medium
- **Recommended Solution:** Add 2 bounded retries with jitter on transient errors/502/503/504/429; redact URL userinfo before storing in `PBeastError.source`; allowlist valid P-BEAST methods; inspect redirect `Location` before labeling `auth_required`; harden `_message()` HTML stripping and schema checks; use single walrus env read.
- **Implementation Complexity:** Low
- **Dependencies:** None (implement together with `ISS-018`)
- **Expected Outcome:** Resilient, clean-failing P-BEAST HTTP client.

### ISS-033 — `timeutil.py` Secondary Temporal & API Consistency Edge Cases
- **Type:** Actual Bug / Temporal Edge Cases
- **Component:** `daq2/timeutil.py:16-102`
- **Problem:** (1) Error messages instruct passing `"a UTC offset"` in `tz`, yet `zone()` rejects `"+02:00"`; (2) year bounds `2000 <= t.year <= 2100` are checked before UTC conversion (`"2000-01-01T00:30+02:00"` returns year `1999`, `"2100-12-31T23:30-02:00"` returns `2101`); (3) whitespace-only `tz="   "` raises `bad_timezone` instead of treating as empty; (4) `to_seconds()` floors sub-second timestamps (dropping up to 999 ms at window `end`) and silently accepts naive datetimes; (5) aware timestamp + `tz="CET"` in summer skips the seasonal mismatch check enforced for naive + `CET`.
- **Evidence:** `daq2/timeutil.py:16-102` (all 5 verified in-memory).
- **Impact:** Subtle off-by-1s boundary misses and inconsistent error behavior across timestamp formats.
- **Severity:** Medium
- **Recommended Solution:** Strip `tz` before checking; support `[+-]HH:MM` in `tz` (or fix error copy); check year bounds post-UTC conversion; require aware `datetime` in `to_seconds()`/`check_window()`/`describe()` and provide `to_seconds_ceil()` for inclusive window ends; enforce CERN seasonal check consistently.
- **Implementation Complexity:** Low
- **Dependencies:** `ISS-013`
- **Expected Outcome:** Air-tight temporal parsing and window boundary math.

### ISS-034 — `series.py` Secondary Numerical, `NaN`, Unsorted-Input & Downsampling Bugs
- **Type:** Actual Bug / Data Integrity
- **Component:** `daq2/series.py:45-141`
- **Problem:** (1) `_same(0, 0.0) == False` splits numeric segments; (2) `statistics()` ignores zero-duration in-window points (`t == end` or duplicate-ms dips) and lets `NaN`/`inf` produce invalid JSON; (3) `silent_gaps()` fails to sort `updates` and misses outages straddling `start`/`end`; (4) `maybe_downsampled()` false-positives on genuine 1 Hz whole-second series and false-negatives if 1 sub-second `prevInterval`/EOV point exists or series hit `MAX_POINTS`; (5) `segments()` doesn't validate sorted input.
- **Evidence:** `daq2/series.py:45-141` (all 5 verified in-memory).
- **Impact:** Missed momentary drops in rate stats, invalid JSON `NaN`, bogus overlapping silent gaps, and misleading downsampling flags.
- **Severity:** Medium
- **Recommended Solution:** Allow `int`/`float` equality in `_same()` while keeping `bool` distinct; filter `math.isfinite()` and include in-window zero-duration points in `statistics()` min/max; sort `updates` in `silent_gaps()`; improve `maybe_downsampled()` to inspect interior point fraction + `MAX_POINTS` truncation; validate/sort `pts` in `segments()`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Numerically sound statistics and gap detection on noisy real-world P-BEAST series.

### ISS-035 — `timeline.py` Secondary Parsing & Performance Bugs
- **Type:** Actual Bug / Performance
- **Component:** `daq2/timeline.py:70-174`
- **Problem:** (1) `flat("BeamDump")` iterates per character (`['B','e',...]`) and `flat(123)` raises `TypeError`; (2) `stop_reason_events()` emits blank events on `[]`, drops repeated identical stop reasons merged by `segments()`, and picks first dict-order `by` within ±5s instead of nearest; (3) `REASON` regex truncates child names containing colons (`DF.TopMIG-IS:HLT`) and rejects error codes containing digits (`ERR1`); (4) `error_events()` uses O(K²) list membership during error floods; (5) `counts()` silently ignores unknown `Event.kind`.
- **Evidence:** `daq2/timeline.py:70-174` (verified in-memory).
- **Impact:** Garbled text on scalar error payloads, dropped second stops, truncated IS child names, and slow processing during error storms.
- **Severity:** Medium
- **Recommended Solution:** Fix `flat()` for non-list scalars; skip empty `why` and process raw points + nearest `caused_by` in `stop_reason_events()`; fix `REASON` regex (`:\s+` + `[A-Z0-9_]+`); use `set` diffing in `error_events()`; validate `Event.kind` consistently.
- **Implementation Complexity:** Low
- **Dependencies:** `ISS-002`
- **Expected Outcome:** Robust, fast event extraction on real ATLAS error storms.

### ISS-036 — `replay.py` Performance, Memory, Concurrency & Window-Fidelity Gaps
- **Type:** Performance / Replay Fidelity
- **Component:** `daq2/replay.py:57-225`
- **Problem:** (1) Line 106 calls `self._updates(i, lo, hi)` twice per series; (2) `object_names()` returns the flat union across all recorded dates regardless of query window; (3) multi-file load overwrites `st.names`, latches `is_string=None`, runs O(F²·N log N) merges, and retains both `points` and `intervals` in RAM forever; (4) `store(directory)` caches unnormalized paths with no cold-load lock; (5) raw exceptions on bad params/corrupt JSON; `_inside()` returns `True` for reversed `lo > hi`.
- **Evidence:** `daq2/replay.py:57-225`.
- **Impact:** Slow fixture loading, doubled RAM usage, window-inaccurate object discovery, and unhandled exceptions on malformed queries.
- **Severity:** Medium
- **Recommended Solution:** Use walrus operator on line 106; accumulate and merge once after reading all files; drop redundant `points` once canonical `intervals` exist; normalize paths + add `threading.Lock` in `store()`; track per-window object lists; raise `PBeastError` on bad params/JSON; check `lo <= hi` in `_inside()`.
- **Implementation Complexity:** Medium
- **Dependencies:** `ISS-001`
- **Expected Outcome:** Fast, memory-lean, thread-safe replay store matching live P-BEAST behavior.

### ISS-037 — `daq2/check_llm.py` Hardcoded Prod URL, Blocking `curl` & Judge FP
- **Type:** Actual Bug / Evaluation Harness
- **Component:** `daq2/check_llm.py`
- **Problem:** Hardcodes CERN production P-BEAST URL (ignoring `PBEAST_URL` and `PBEAST_REPLAY`), invokes synchronous `subprocess` `curl` inside `async` context blocking the event loop, and `check_state("No data was archived.", "NONE")` returns `True` (false positive).
- **Evidence:** `daq2/check_llm.py`.
- **Impact:** Live-check harness cannot target staging/sim/replay servers and misgrades `"NONE"` states.
- **Severity:** Medium
- **Recommended Solution:** Respect `PBEAST_URL` (via `pbeast.base_url()`), use async `httpx` or `asyncio.to_thread`, and fix `check_state()` to require `"NONE"` as a standalone state token rather than substring match against `"no data"`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Accurate, configurable verification script.

---

## Low Issues

### ISS-038 — `catalog.py` `RootController` Inconsistency, Incomplete `RATES` & Mutable Globals
- **Type:** Technical Debt / Coupling
- **Component:** `daq2/catalog.py:10-11,42-44,67-90`
- **Problem:** `SERIES["rc_state"]`/`"rc_fault"` hardcode `RunCtrl.RootController` (wrong for partition `"initial"`, which uses `RunCtrl.DefaultRootController`), forcing special-case exclusions in `bench/record.py:75`. `RATES` omits bandwidth/rate series present in `SERIES`. Dicts are mutable module globals.
- **Evidence:** `daq2/catalog.py:10-11,42-44,67-90`, `daq2/bench/record.py:75`.
- **Impact:** Subtle partition bugs if callers use `SERIES["rc_state"]` directly on `"initial"`; accidental runtime mutation risk.
- **Severity:** Low
- **Recommended Solution:** Route RC state/fault lookup through `run_control(partition)` uniformly, audit/document `RATES` scope, and wrap catalog dicts in `types.MappingProxyType`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Single source of truth for partition-aware series catalog.

### ISS-039 — Test Isolation & Coverage Gaps (`conftest.py`, `sim_pbeast.py`, Edge Cases)
- **Type:** Testing Gap
- **Component:** `daq2/conftest.py:9-25`, `daq2/test_*.py`, `daq1/test_*.py`, `common/tests/*.py`
- **Problem:** `conftest.py`'s `server` fixture fails to clear `PBEAST_REPLAY`/`PBEAST_URL` (local shell env vars break tests); `sim_pbeast.py` has 0% coverage; `test_replay.py` bundles 8 unrelated `bench/judge.py` tests + `sys.path` hacks; missing tests for security/regex/EOV/DST/concurrency/UI edge cases.
- **Evidence:** `daq2/conftest.py:9-25`, `daq2/test_replay.py:10-11,105-168`.
- **Impact:** Developer environment leakage causes flaky test runs; regressions in simulator, judge, and core edge cases go undetected.
- **Severity:** Low
- **Recommended Solution:** Clear `PBEAST_REPLAY`/`PBEAST_URL` in `conftest.py`, split judge tests into `daq2/bench/test_judge.py`, add `test_sim_pbeast.py`, and add targeted regression tests per [10-testing-strategy.md](file:///home/suyash/codes/atlas-agent/docs/audit/10-testing-strategy.md).
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Hermetic, comprehensive offline test suite.

### ISS-040 — Minor Typing, Precision & Immutability Ergonomics
- **Type:** Engineering Best Practice
- **Component:** `daq2/errors.py:10`, `daq2/series.py:77-79,88-93`, `daq2/timeline.py:18-28,206`, `common/tdaq_common/tdaq.py:21-25`
- **Problem:** `PBeastError.code: str` lacks `Literal`/enum typing; `timeline.Event` is `frozen=True` with mutable `detail: dict`; `timeline.ordered()` tie-breaks alphabetically by `e.text` (putting `"0 Hz starts"` before `"dip ends"` at equal timestamps); `conclusion()` accesses `x.detail["held_seconds"]` without `.get()`; `tdaq.describe()` drops millisecond precision and accepts naive datetimes; `series.value_at` wording on exact `s.start == t < s.end` and `next_entry` inefficiency.
- **Evidence:** Cited lines across `errors.py`, `series.py`, `timeline.py`, `tdaq.py`.
- **Impact:** Minor diagnostic imprecision and fragile refactoring surface for error codes.
- **Severity:** Low
- **Recommended Solution:** Define `ErrorCode = Literal[...]` in `errors.py`; add semantic tie-break priority (`end` before `start`) in `timeline.ordered()`; use `.get()` in `conclusion()`; optionally include ms in `describe()` when sub-second; iterate `zip(segs, segs[1:])` in `next_entry()`.
- **Implementation Complexity:** Low
- **Dependencies:** None
- **Expected Outcome:** Cleaner type safety and more accurate event ordering/formatting.
