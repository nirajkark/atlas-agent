# ADR-006: Structural Guardrails & Grounding v2 Without Pre-LLM Intent Regex Filters

- **Status:** Accepted (Target — Implement in Phase 1)
- **Preserves:** Commit `1cec23d` (`agents: drop the pre-model control-word filter`) and commit `0ee96a2` (`common: remove the regex filters around the model`)
- **Baseline References:** `common/tdaq_common/checks.py`, `common/tdaq_common/grounding.py`, `docs/BENCHMARKING.md` (L53–56)

## Context

Earlier iterations of the codebase wrapped the LLM in pre-model regex filters for control verbs, greetings, tool-meta questions, causal words (`"because"`/`"due to"`), and silent post-answer zone rewriting (`repair_zones`). Commits `1cec23d` and `0ee96a2` removed them because they misfired in real testing:
- Control-verb regexes refused legitimate read questions: *"Start time of the last run?"*, *"Stop reason of the last run?"*, *"Change in L1 triggers between 08:00 and 09:00?"*.
- Greeting and tool-meta word lists misfired on *"I am looking for the ATLAS state"* and *"What tools does ATLAS use for the trigger?"*.
- Because all backend clients only send HTTP `GET` requests, pre-LLM control-verb regexes added zero physical safety.

Meanwhile, auditing `testing` (`a47a8fd`) and live benchmarks (`docs/BENCHMARKING.md` L53–56) identified **four real, empirically observed 20B-model failure modes** that *do* require deterministic guardrails:
1. **Missing-timezone guessing (`is_archive`):** `gpt-oss-20b` silently passed `timezone="CERN"` in 2/3 runs when asked *"Was ATLAS running at 08:00 on 20 October 2025?"*.
2. **Stale live follow-ups (`is_live`):** `_TELEMETRY_CLAIM` (`checks.py` L36–42) fails to match `"ATLAS is still running"`, `"remains in RUNNING"`, `"It's running"`, `"fault=true"`, and STOP drain states, letting Turn-2 follow-ups return cached Turn-1 text without calling Webis.
3. **History pollution & retry bugs (`checks.py`, `agent.py`):** 5xx retries wipe `prior` and mis-slice `turn_msgs = msgs[len(prior):]`; `_retry_messages()` leaves orphan `AIMessage(tool_calls)`; `[Unverified]`/`[Check:]` replies are saved into history.
4. **Grounding leaks (`grounding.py`):** Trailing-zero tolerance accepts `"1000 Hz"` for `1400`; `SCALES` lets `run_number=512345` pass `"Run 512"`; unstripped `detail` text leaks limit numbers (`100`) as evidence; FSM states and booleans are unchecked.

## Decision

1. **Do NOT re-introduce pre-LLM control-verb, greeting, or tool-meta regex filters**, and never silently rewrite model output text.
2. **Enforce safety structurally across four deterministic layers:**
   - **Backend & Effect layer:** `GET`-only HTTP clients (`follow_redirects=False`), 4-value `EffectClass` rejecting `subscribe`/`mutate` ([ADR-005](ADR-005-four-value-effect-taxonomy.md)), strict path/series hygiene (`object_url` error fix, `pbeast.series_id` whitespace rejection), and 64 KB output caps.
   - **Targeted Input Gates (`tdaq_runtime/guardrails/input_gates.py`):** Keep `is_pasted_table` and add one narrowly scoped service hook for `is_archive`: if a clock time (`HH:MM` / `HH.MM` / `am`/`pm`) appears with no timezone indicator in the turn or last 2 turns of history, ask *"CERN local time or UTC?"* immediately (and save the exchange to `history` so Turn 2 `"CERN time"` executes cleanly).
   - **Live-Freshness & History Hygiene (`guardrails/freshness.py`, `agent/loop.py`, `agent/cli.py`):** Fix 5xx `prior` preservation + `turn_msgs` slice offset; fix `_retry_messages()` to drop paired `AIMessage(tool_calls)`; expand `_TELEMETRY_CLAIM` to cover `"still running"`, `"remains"`, contractions, STOP drain states, `ABSENT`, `fault`/`busy`, lumiblocks, and event counts; stamp saved `is_live` history replies as stale snapshots; never save `[No answer]`, `[Unverified]`, or `[Check:]` replies to history.
   - **Typed Grounding v2 (`guardrails/grounding.py`):** Extract typed facts directly from parsed tool JSON — exact-match IDs (`run_number`, `lumiblock`, future PIDs), bounded rounding tolerance, stripped prose/meta keys (`detail`, `header`, `summary`, `*_note`), FSM/process state & boolean consistency checks, and archive-only cross-turn grounding (forbidding Turn-1 live telemetry in Turn-2 `is_live` grounding).

## Alternatives Considered

- **Re-introduce an "imperative-only" pre-LLM control-verb classifier (proposed in RFC-001):** Rejected because natural-language imperative detection is still brittle in English (e.g., *"Stop showing me old runs"*, *"Reset my conversation history"*) and adds zero physical safety over `GET`-only backends.

## Consequences

- **Positive:** Eliminates every empirically observed 20B failure mode with zero false refusals on legitimate read questions; keeps all safety guarantees unit-testable in offline CI.
- **Tradeoff:** Control refusals take one LLM turn instead of `0.0 s` — acceptable because `GET`-only backends make control actions impossible and legitimate read queries are never falsely blocked.
