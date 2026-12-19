# Assumptions & Open Questions for Supervisor Verification

This document tracks every remaining parameter, mapping, and deferred feature on branch `testing` against the official project files:
- `instructions-NepalGroup-1.pdf` (task specification)
- `ATLAS(1).html` and `ATLAS(1).js` (official Run Status webpage reference)
- `expert-shifter-questions(1).xlsx` (Run Control shifter questions)
- `agent_testing_points_of_discussion.pdf` (supervisor testing feedback)

**Zero unverified heuristics remain in the code.** All unverified cutoffs and extras have been removed and listed in Section 3 below for explicit supervisor sign-off before any re-introduction.

---

## 1. Verified Directly by Provided Reference Files (Not Assumptions)

- **Separate MCP servers & stack:** `daq1/` (live IS via Webis) and `daq2/` (archived IS via P-BEAST) using FastMCP, LangChain/LangGraph, and CERN AI Gateway (`instructions-NepalGroup-1.pdf`, pp. 1–5).
- **2-hour P-BEAST query window cap (`MAX_WINDOW = 2h`):** Explicitly stated in `instructions-NepalGroup-1.pdf`, p. 4 (*"Please avoid massive queries. To carry on this exercise, a time window of at most a couple of hours may be enough."*).
- **Verified IS paths & units from `ATLAS(1).html` & `ATLAS(1).js`:**
  - `RunCtrl.RootController.state == 'RUNNING'`, `RunParams.Ready4Physics.ready4physics`
  - `RunParams.LumiBlock.{RunNumber, LumiBlockNumber}`, `RunParams.RunInfo.activeTime` (`HH:MM:SS`), `RunParams.RunParams.{run_type, T0_project_tag, recording_enabled, max_events, timeSOR}`
  - `DF.HLTSV.Events.LVL1Events`, `DF.TopMIG-IS:HLT.info.OutputDeliveredEvents`, `DF.TopMIG-IS:HLT.Counters.Global.WritingTotalEvents`
  - `initial.LHC.StableBeamsFlag.value` (`1 = stable beams`) & `initial.LHC.BeamEnergy.value` (`GeV`)

---

## 2. Remaining Technical Parameters in Code (Need Supervisor Confirmation)

| ID | Component & File | Current Behavior / Value | Why It Exists | Question for Supervisor |
|----|------------------|--------------------------|---------------|-------------------------|
| **A1** | `common/tdaq_common/tdaq.py` (`ROOT_CONTROLLER`) | Uses `DefaultRootController` for partition `initial` and `RootController` for all other partitions. | Observed live in Webis and P-BEAST (`initial` publishes `RunCtrl.DefaultRootController`). | Are there other partitions with non-standard top Run Control object names, or should we discover it dynamically from `RunCtrl`? |
| **A2** | `daq1/server.py` (`WEBIS_TZ`) | Defaults to `Europe/Zurich` when formatting IS `updated` timestamps (`DD/MM/YY HH:MM:SS`). | Webis returns server local time without a timezone offset. | Is `Europe/Zurich` always correct across testbed and P1 Webis instances? |
| **A3** | `daq2/catalog.py` (`SERIES`, `RATES`) | Named P-BEAST `(class, attribute, object)` shortcuts for RunParams, DF counters/rates, and CTP dead time (`CtpBusyInfo.../ctpcore_objects[9]`) matching `ATLAS(1).html` and the Grafana Basic Dashboard. | Verified live on P-BEAST so operators don't need to type full IS paths. | Please confirm whether all entries in `daq2/catalog.py` should stay or if any should be renamed/removed for TDAQ release independence. |
| **A4** | `daq2/pbeast.py` (`MAX_POINTS`, `prev_seconds`) | `maxDataPoints=5000`, `prevInterval=60`, `nextInterval=0`, `readRawData=true`, `isRegexp=false`. | Overrides P-BEAST defaults (`maxDataPoints=100`, `isRegexp=true`, downsampling). | Please confirm these P-BEAST `readSeries` query parameters are appropriate. |
| **A5** | `daq2/server.py` (`LAST_N_MAX_CHUNKS`, `LAST_N_LOOKBACK_DAYS`, `MAX_CONTROLLERS`) | `last_n` without `start`/`end`: finds the newest archived point in one `prevInterval` call (up to **30 days** back), then walks backwards at most **6 chunks** of 2 h. `get_controllers_at` counts the controllers first and refuses a regex query over more than **100** (the user is asked for one controller). | Keeps every P-BEAST request small. | Are 30 days, 6 chunks and 100 controllers acceptable bounds for P-BEAST? |
| **A6** | `daq2/validation.py` (`CACHE_TTL_SECONDS`) & `daq1/validation.py` | `daq2` caches `getPartitionNames` and `getClassNames` for **5 minutes** (300 s) for case-insensitive input validation. `daq1` currently has **no cache** (queries `GET /info/current` on every partition-scoped call). | Avoids repeated metadata HTTP calls on every tool invocation. | Is a 5-minute TTL acceptable for `daq2` (`is_archive`), and should `daq1` (`is_live`) add a short partition-list TTL cache (e.g. 15–30 s) or keep querying live every time? |
| **A7** | `daq1/server.py` (`_transition_unit`, L83–96) & `daq2/server.py` (`get_controllers_at`, L895) | **`daq1` (since commit `c1af187`) now reads `"ms"` dynamically** from IS attribute descriptions and computes `transition_time_seconds` (falling back to `"not stated by IS"` if absent). **`daq2` still emits raw unitless integers** because P-BEAST does not return IS attribute descriptions. | Observed live in Webis (`"Time taken by the last transition in milliseconds"`), but P-BEAST omits attribute descriptions. | Please confirm whether `RCStateInfo.transitionTime` is universally in milliseconds (`ms`) across all archived controllers in P-BEAST so `daq2` (`is_archive`) can attach `"ms"` and `transition_time_seconds` safely. |
| **A8** | `TriggerState.triggerStatus`, `HoldTriggerInfo`, & out-of-membership apps (NOT wrapped yet) | Verified live in P-BEAST (`ATLAS.TriggerState.triggerStatus.RunCtrl.TriggerState` returns integers `1`, `2`; `ATLAS.HoldTriggerInfo` exists; `Setup`/`EnabledResource` exist), but meanings are not self-describing. | Needed for *"Is trigger on hold?"* and *"Any application out of membership?"* from `expert-shifter-questions(1).xlsx`. | Please confirm: (a) exact enum mapping of `TriggerState.triggerStatus` (`1`, `2`, ...) and authoritative `HoldTriggerInfo` object(s); (b) authoritative IS/OKS source for out-of-membership status. |

---

## 3. Removed Unverified Heuristics & Extras (Do Not Re-Add Without Explicit Approval)

Every item below was **removed** on branch `testing` because it was an unverified assumption or outside the core task:

1. **P-BEAST staleness cutoffs (`MAX_STALENESS = 5 min`, `RUN_STALENESS = 2h`) & `showAllUpdates` silent-gap check (`daq2/series.py`, `daq2/server.py`):** Removed. DAQ-2 now returns the archived value strictly from P-BEAST points and end-of-validity (`null`) markers together with exact `published_before` / `published_after` timestamps. *Question: should a staleness cutoff exist at all, and if so, what verified threshold?*
2. **Archive freshness / lag probing (`daq2/freshness.py`, `get_data_freshness`, 60-day `initial.LHC.BeamEnergy` probe):** Removed — not requested in `instructions-NepalGroup-1.pdf` and relied on assuming `LHC.BeamEnergy` is the archive heartbeat. *Question: is there an official P-BEAST archive-lag endpoint, or should freshness probing stay removed?*
3. **Extra `OLC` & `LHC` catalog shortcuts (`fill_number`, `luminosity`, `pileup_mu`, `beam_mode`, `lhc_message`):** Removed from `daq2/catalog.py` (only `initial.LHC.BeamEnergy` and `initial.LHC.StableBeamsFlag` from `ATLAS(1).html` remain; any other series is still readable via `get_series`). *Question: should `OLC` / `LHC.BeamMode` shortcuts be included?*
4. **Combined IS + P-BEAST MCP server & demo web UIs (`assistant/`, `daq2/ui.py`):** Removed — DAQ-1 and DAQ-2 are strictly separate MCP servers and CLI agents.
5. **PMG diagnostics (`trace_error_chain`):** Removed — PMG is not involved for now.
6. **Meaning Layer & heuristic rules (`get_taking_data_*`, `get_problem_*`, `get_stable_beams_*`, `get_rate_anomalies` 10% dip rule, `get_incident_timeline`, `summarize_period`, `explain_tdaq_term`, `get_ros_at`):** Removed until operational definitions are explicitly specified by the ATLAS TDAQ team.
7. **Live IS staleness heuristic (`STALE_AFTER_S = 3600`):** Removed — DAQ-1 reports exact IS states alongside `is_updated` / `is_updated_time`.
8. **Silent `partition="ATLAS"` defaults:** Removed everywhere — every partition-scoped tool requires an explicit partition.

---

## 4. Verified Shifter-Questions Coverage (`provided/expert-shifter-questions(1).xlsx`)

Every question from the Run Control shifter list was checked directly against the live CERN Webis and P-BEAST APIs:

| Shifter Question | Supported Now? | Verified IS / P-BEAST Source or Other DAQ Service Required |
|---|---|---|
| *Is initial partition RUNNING? / Is initial partition in error state?* | **Yes (DAQ-1)** | `get_run_state("initial")` -> `RunCtrl.DefaultRootController` (`state`, `fault`, `errorReasons`, `badChildren`). |
| *What is the status of ATLAS partition?* | **Yes (DAQ-1)** | `get_partition_overview("ATLAS")` / `get_run_state("ATLAS")`. |
| *Is data recording disabled in my partition?* | **Yes (DAQ-1)** | `get_run_info(partition)` -> `RunParams.RunParams.recording_enabled`. |
| *Why is the RunControl tree in error now?* | **Partial (DAQ-1) + ERS** | `get_controllers(partition, only_faults=True)` gives `fault`, `errorReasons`, `badChildren` from `RunCtrl.*`. Detailed error logs require **ERS**. |
| *Why is the RunControl busy? / Why can't I stop ATLAS?* | **Partial (DAQ-1/DAQ-2) + ERS** | `get_controllers(..., only_busy=True)` / `get_controllers_at(..., only_busy=True)` reports which controllers have `busy=true` and `currentTransitionName`. Deeper root cause requires **ERS**. |
| *Which application took longer in executing the last command/transition?* | **Yes (DAQ-1/DAQ-2)** | `get_controllers` (`daq1`: derives `"ms"` from IS descriptions + `transition_time_seconds`) / `get_controllers_at` (`daq2`: raw `RCStateInfo.transitionTime`, unit confirmation pending in A7). |
| *Was the partition in Running state on date dd/mm/yyyy at hh.mm?* | **Yes (DAQ-2)** | `get_state_at(partition, time, timezone)`. |
| *When was the last command sent to the RootController? / What are the last 10 commands sent and when?* | **Yes (DAQ-2)** | `get_rc_commands(partition, last_n=10)` reads archived `RCStateInfo.lastTransitionName` & `lastCmdName` with timestamps. *(Live IS does not publish send timestamps.)* |
| *When did the last run start / when was the last run stopped?* | **Yes (DAQ-1 & DAQ-2)** | Live IS: `get_run_info` (`timeSOR`, `timeEOR`). P-BEAST: `get_state_transitions(partition, last_n=...)` & `get_rc_commands(partition, last_n=...)` *(P-BEAST rejects `readSeries` on `time`-typed `RunParams.timeSOR`/`timeEOR` with `data type time is not supported`)*. |
| *Who sent the last command to the RootController?* | **No (Other Service)** | Verified live: `RCStateInfo.lastCmdFull` & `lastTransitionFull` XML contain no sender/user field. Requires **Run Control logs / ERS / Access Manager**. |
| *Is the RootController alive?* | **Partial (DAQ-1) + PMG** | IS shows whether `RunCtrl.RootController` is published and its `is_updated` time; true OS process liveness (PID/process status) requires **PMG** (not involved for now). |
| *Is trigger on hold? / Since when?* | **Pending A8 (DAQ-2)** | `TriggerState.triggerStatus` & `HoldTriggerInfo` exist in P-BEAST; waiting on supervisor confirmation of enum values (A8). |
| *Any relevant application not up but ignored (out of membership)?* | **Pending A8 (Configuration/OKS)** | Requires **Configuration (OKS)** or confirmed IS `Setup`/`EnabledResource` rules (A8). |
| *Can I put out of membership / restart application X now?* | **No (Operational Decision)** | Read-only IS/P-BEAST agents cannot authorize or advise operational interventions (requires **Configuration/OKS + Run Control + shift procedures**). |
| *What is the status of application X (RunCtrl, Setup, PMG)?* | **Partial (DAQ-1)** | `get_controllers(partition, name_contains="X")` gives `RunCtrl` status; `read_is_object` can read `Setup`; **PMG** is excluded for now. |

---

## 5. Model Selection & Reproducibility Questions

1. **Target CERN AI Gateway models:** Which models currently hosted on `https://aigw.cern.ch/` (e.g., `gpt-oss-20b`, Qwen family models) should be included in the consistency and performance benchmark (`benchmarks/run_benchmark.py`)?
2. **Batch-inference consistency:** Even with `temperature=0` and `seed=0`, CERN IT AI Gateway batch inference can still produce slightly different outputs across identical prompts. Should we report multi-run tool-sequence (`pass^k`) and exact-text consistency rates across N repeats comparing candidate models side by side?

---

## 6. Active Production-Architecture Sign-Offs (Phase 1–2)

Architectural decisions already settled for the target workspace restructure are documented in [docs/adr/README.md](adr/README.md) (`ADR-001` through `ADR-008`, including semantic naming `is_live` / `is_archive` and strict `available=False` for absent live partitions). The remaining operational preferences below need confirmation before or during Phase 1–2 implementation:

| ID | Topic | Recommended Default | Alternative | Priority |
|---|---|---|---|---|
| **D1** | **Default MCP tool profile** (`--profile full \| run_control`) | Keep all verified tools enabled by default (`10` in `is_live`, `18` in `is_archive`); expose `--profile run_control` as an opt-in flag if adding A8/new tools degrades 20B tool selection. | Switch default immediately to `--profile run_control` and put DF/LHC tools behind `--profile full`. | Medium |
| **D2** | **Tool presentation sentences (`header` / `summary`)** | Keep `header` (`is_live`) and `summary` (`is_archive`) for 20B model accuracy while excluding them from Grounding v2 numeric sources; revisit only with A/B benchmark data. | Strip all human-readable sentences from MCP tool envelopes immediately. | Medium |
| **D3** | **Grounding failure policy** | Keep `mark` (`[Check: ...]`) as default; benchmark `retry_once_then_mark` behind a config flag before changing default. | Hard-block replies on any grounding mismatch. | Medium |
| **D4** | **Non-root controller history in `is_archive`** | Add an optional `controller` argument to `get_state_transitions`, `get_rc_commands`, and `get_state_durations` (defaulting to root controller). | Keep root-only; require `get_series` for child controllers. | Low/Med |
| **D5** | **Deliverable 2 model roster** | Benchmark `gpt-oss-20b` and `qwen3.8-27b-fp16` (3 repeats, single + multi-turn). | Add `hf-qwen3-32b-awq` as a third reference model. | Medium |
