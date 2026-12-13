# 07 — AI / ML & Evaluation Assessment

> **Audited Commit:** `8d27b4f` (`suyash`)  
> **AI Stack:** CERN AI Gateway (LiteLLM OpenAI-compatible proxy, default model `gpt-oss-20b`, `temperature=0`), `langchain.agents.create_agent` (LangGraph ReAct loop), FastMCP stdio tool servers, deterministic post-answer verification (`tdaq_common/checks.py` + `grounding.py`), offline benchmark suite (`daq2/bench/`).

---

## 1. Is Every AI Component Technically Justified?

**Yes—with one important caveat.**
- **Justified:** Natural-language-to-tool routing + concise shift-room synthesis over 40 live/archived TDAQ tools delivers real operator value. Encoding domain math (staleness, EOV, DST, rate drops, timelines) in deterministic Python tools instead of asking a 20B LLM to compute over raw telemetry is the single best architectural decision in the repo.
- **Over-engineered / Misplaced:** Relying on regex post-filters (`grounding.py`, `CAUSAL`, `CONTROL`) to compensate for 28 overlapping verbose tool schemas (~7.2k fixed tokens/turn) and contradictory prompt rules creates brittle edge failures. Fixing schema clarity, prompt consistency, and structured tool contracts will outperform adding more regex patches.

---

## 2. Deep Audit of Runtime Guardrails (`checks.py` & `grounding.py`)

### 2.1 `grounding.py` Fails Both Precision and Recall (`ISS-009`)
Verified in-memory against `common/tdaq_common/grounding.py`:

| Failure Mode | Concrete Verified Example | Root Cause in Code |
| :--- | :--- | :--- |
| **Hallucinated dates pass** | Answer invents `2029-12-31` → `ungrounded()` returns `[]` | `DATE` adds answer dates to `used` without checking membership in `sources` (`grounding.py:105-115`). |
| **Negative & attached-unit numbers skipped** | `-99999 Hz`, `99999Hz`, `500ms`, `100-99999`, `100/99999`, `1.5e9` all pass unflagged | `NUMBER` regex misses leading `-`, attached alphabetic units, ranges, ratios, scientific notation (`grounding.py:23-24`); `_numbers()` calls `abs()` (`grounding.py:43-50`). |
| **URL & timestamp pollution lets huge fabrications pass** | Against a simple `get_run_state` payload (`http://127.0.0.1:8080/...`), `"ATLAS recorded 100000 events"`, `"trigger rate is 8080 Hz"`, `"127 kHz"` all pass with `[]`! | URL digits (`127`, `0`, `1`, `8080`) + timestamp digits are extracted into `sources` and expanded across 15 `SCALES` × `0.5 * 10**trailing_zeros` (`grounding.py:61-69`). |
| **Valid ISO offsets falsely flagged** | `2025-10-20T08:00:00+01:00` flagged as ungrounded `['01:00']` | Regex treats `+01:00` offset as a standalone clock time. |
| **Markdown breaks zone repair** | `**01:24:05** **CET**` skipped by `repair_zones()` | Regex requires plain whitespace between time and zone token. |
| **Space merges separate numbers** | `"Blocks 12 345"` parsed as `12345` | ASCII space allowed as thousand separator in `NUMBER`. |

**Architectural Fix:** Never scan raw stringified JSON including URLs and metadata keys. Extract verified numbers/dates/timestamps exclusively from **telemetry value fields** (excluding `source`, `url`, `series`, `note`, and user question text), verify dates against source dates, preserve numeric sign, and tighten regex boundaries.

### 2.2 `checks.py` State-Machine & Guardrail Contradictions (`ISS-012`, `ISS-028`)
1. **Direct contradiction with `get_incident_timeline` (`ISS-012`):** `timeline.py:159-162` emits `"Stop reason recorded by Run Control: ... (caused by LHC)"` and `server.py:481-482` instructs the LLM to quote it; when the user asks `"Why did the run stop?"`, `checks.CAUSAL` matches `"caused by"` and **withholds the entire answer**.
2. **Sticky flags across retries (`ISS-028`):** `unverified`, `causal`, and `overclaim` state leaks from earlier failed attempts into later valid attempts, and returning via `overclaim` bypasses `CAUSAL`.
3. **Broken `CONTROL` intent detection (`ISS-028`):** Runs only when the model made zero tool calls (so a model that calls a read tool before saying something control-like bypasses it); misses `disable`, `clear`, `kill`, `abort`, `shutdown` (failing 2 of the repo's own `questions.py:326-327` control questions); falsely triggers on `"Start by telling me the run state"`.
4. **Wrong timeout diagnosis & invalid chat-template retry (`ISS-028`):** `APITimeoutError` inherits from `APIConnectionError` in `openai`, so slow gateway timeouts print `"check the VPN"`. Appending `[HumanMessage]` via `msgs[:-1] + [user]` can place a `user` turn immediately after a `ToolMessage`, violating strict OpenAI/LiteLLM chat templates.
5. **Untrusted text → verbatim `conclusion` prompt injection (`ISS-007`):** System prompts (`daq1/agent.py:52`, `daq2/agent.py:57`) command the model to repeat `conclusion` verbatim, while `get_problem_at` and `timeline.py` interpolate raw external error/LHC strings into `conclusion` and `daq1`'s `read_is_object` doesn't isolate IS attribute keys from `"conclusion"`.

---

## 3. Prompt & Tool-Schema Engineering (`ISS-021`)

- **Fixed Overhead:** `daq2` ships **28 tools = 24,086 chars (~6,021 tokens)** + `system_prompt` **4,658 chars (~1,164 tokens)** = **~7,185 input tokens per turn**. For a 20B open-weight model (`gpt-oss-20b`), 28 closely overlapping tools (`get_state_at`, `get_taking_data_at`, `get_taking_data_periods`, `get_stable_beams_at`, `get_stable_beams_periods`, `get_problem_at`, `get_problem_periods`, `get_state_transitions`, `get_state_durations`, etc.) increase both latency and tool-selection confusion.
- **Verified Prompt/Docstring Contradictions:**
  1. `get_taking_data_at` vs `get_stable_beams_at` overlap on beam+running wording.
  2. `"Always call a tool before answering"` contradicts `"Ask for a timezone if missing"` and `"Do not call archive tools for 'right now' questions"`.
  3. `"Never state why something happened"` contradicts `get_incident_timeline`'s instruction to quote `StopWhileBeamInfo`.
- **Single-Turn Context Loss:** Both CLIs and Web UI drop message history after 1 turn, breaking the agent's own clarification workflow (timezone/window follow-ups).

---

## 4. Deep Audit of Benchmark & Evaluation Rigor (`daq2/bench/` & `plan/*.md`)

This is one of the highest-impact findings of the audit: **current benchmark reports cannot be trusted as scientific proof without fixing four methodological defects.**

### 4.1 Confounded `TDAQ_MEANING` Ablation (`ISS-003` — Critical)
The repo's headline experiment compares `TDAQ_MEANING=on` vs `TDAQ_MEANING=off`. However, `off` mode does not merely remove domain interpretation—it **cripples data access**:
- `problem` questions: `off` mode has **no tool to read RC errors/faults** because `get_controllers_at` refuses partition `"ATLAS"`.
- `anomaly` & `timeline` questions: `off` mode only has `get_series`, which truncates at `MAX_SEGMENTS = 50` (~4 minutes of 5-second L1 rate data) while questions span 30–120 minutes.
- Hidden rubric: `anomaly` grades against a 10% drop threshold never stated in the question text.
- Fixture errors: 11 `not_recorded` replay errors penalized `off` runs.

### 4.2 Contaminated `heldout`, Degenerate Splits & Class Starvation (`ISS-004` — Critical)
- **Data leakage:** `20261211-stable-beams-gpt-oss-20b-heldout.md` documents inspecting `heldout` failures, building `get_stable_beams_at` specifically to fix them, and re-running `heldout`. `heldout` is no longer a held-out test set.
- **Degenerate split:** Unstratified hash split placed **0 `timeline`** questions in `heldout`.
- **Positive-class starvation:** Across all **329** questions (`dev=122, heldout=52, fresh=155`), only **4** are `problem=True` (**0/20** in `fresh`!). A trivial model answering `"no problem"` scores 100% on `fresh` problem queries.
- **Missing dimensions:** **0** UTC/CET/CEST/DST conversion questions; rigid f-string question templates; **8+ tools** (including `get_ros_at`, `get_state_durations`, `get_counter_change`, `get_data_freshness`) have **zero** questions in `testset.json`.

### 4.3 Verified Judge False Positives & False Negatives (`ISS-024` — High)
All 6 defects verified directly against `daq2/bench/judge.py`:
1. `now` judge lacks `re.I` → fails `"Information Service or DAQ-1"`, passes `"According to the archive, ATLAS is running right now"`.
2. `yesno` flips polarity on `"no faults"` / `"no interruption"`.
3. `timeline` checks minute digits and event keywords independently without pairing them or checking negation.
4. `why` judge's `about_tools` clause exempts fabricated causal claims if the answer also mentions `"archive"`.
5. `has_number(answer, 0)` matches `"00"` inside timestamps like `08:00:00`.
6. `yesno_names` only verifies the first bad child (`[:1]`), ignoring missed faults.
- Additionally: `questions.py` shares `catalog`/`pbeast`/`replay.Store` with the system under test (shared failure modes); `tool_vs_key.py` covers only 2/8 rule tools and strips `rate_unknown`; `E8` is missing from `cases.py` despite docs claiming `E1–E10`; `bench/run.py` lacks `pass^k`/`pass@k`, token/cost/git-SHA telemetry, and timeout abort safety.

### 4.4 Critical Review of `plan/*.md` (`ISS-027` — High)
- `plan/research-plan.md` & `plan/upgrade-plan.md` claim `"Nothing built yet"` in headers while simultaneously marking `provenance` (E2 — dead code) and OpenTelemetry `traces` (E5 — plain local JSONL) as completed.
- Reference unbuilt P-BEAST `getAnnotations` endpoint, local macOS paths (`/private/tmp/claude-501/...`), and unverified arXiv citation IDs.
- `plan/analysis.md:42-48` compares numbers from different code revisions without versioning.
- Stage 5 proposes **11,844 LLM runs** with no token/cost/rate-limit/runtime budget (at ~20k tokens/run, that is **~237M tokens** and dozens of wall-clock hours if serial).

---

## 5. Recommended AI Engineering Direction (Pragmatic, Not Buzzword-Driven)

1. **Do NOT add RAG/vector DBs or multi-agent swarms** — the problem is structured deterministic telemetry lookup, not unstructured document search.
2. **Fix the deterministic guardrails first:** Structured telemetry-only `grounding.py` (`ISS-009`), clean `checks.py` state machine + `StopWhileBeamInfo` alignment (`ISS-012`, `ISS-028`), and prompt-injection isolation (`ISS-007`).
3. **Slim & clarify the tool surface:** Consolidate overlapping tools/docstrings (`ISS-021`) to cut fixed input tokens ~35–45% and eliminate all 3 prompt contradictions.
4. **Add bounded multi-turn memory (last 4–6 turns)** in CLI & Web UI (`ISS-023`) so clarification questions actually work.
5. **Rebuild evaluation scientific rigor:** Fix `judge.py` (`ISS-024`), create an unconfounded equal-access `meaning=off` baseline (`ISS-003`), freeze a stratified `heldout_v2` with balanced positive incidents + UTC/DST + `get_ros_at` coverage (`ISS-004`), and track `pass^k`, git SHA, latency, and token usage in `bench/run.py`.
