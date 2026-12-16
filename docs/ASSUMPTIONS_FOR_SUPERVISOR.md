# Assumptions & Open Questions for Supervisor Verification

On the `testing` branch, all unverified heuristics (meaning layer rules, 10% L1 rate drop threshold, 1-hour live IS staleness cutoff, PMG error tracing, combined MCP server, and default `partition="ATLAS"` fallbacks) have been **removed**.

Every remaining technical constant or mapping in the codebase is listed below for explicit supervisor review and approval before being treated as a verified requirement.

---

## 1. Remaining Technical Parameters in Code (Need Verification)

| ID | Component & File | Current Behavior / Value | Why It Exists | Question for Supervisor |
|----|------------------|--------------------------|---------------|-------------------------|
| **A1** | `common/tdaq_common/tdaq.py` (`ROOT_CONTROLLER`) | Uses `DefaultRootController` for partition `initial` and `RootController` for all other partitions. | Observed in Webis and P-BEAST (`initial` publishes `RunCtrl.DefaultRootController`). | Are there any other partitions with a different top Run Control object name, or should we discover it dynamically from `RunCtrl`? |
| **A2** | `daq1/server.py` (`WEBIS_TZ`) | Defaults to `Europe/Zurich` when formatting IS `updated` timestamps (`DD/MM/YY HH:MM:SS`). | Webis returns server local time without a timezone offset. | Is `Europe/Zurich` always correct for every Webis instance (testbed and P1), or should we omit timezone conversion unless configured? |
| **A3** | `daq2/catalog.py` (`SERIES`, `CONDITIONS`) | Hardcodes named P-BEAST `(class, attribute, object)` triples (e.g. `HLTSV.Rate`, `SFOngCounters.WritingEventRate`, `CtpBusyInfo.../ctpcore_objects[9]`, `initial/LHC.*`, `OLC/OCLumi.*`). | Verified once on 2025-10-20 archive data so operators don't need to remember full IS paths. | Should these named series shortcuts be kept as-is, pruned to a smaller verified subset, or adjusted for TDAQ release independence? |
| **A4** | `daq2/timeutil.py` (`MAX_WINDOW`) | Hard cap of **2 hours** per P-BEAST query window. | Prevents heavy raw `readSeries` queries from overloading P-BEAST. | Is 2 hours the right maximum window, or should it be configurable / different? |
| **A5** | `daq2/pbeast.py` (`MAX_POINTS`, `prev_seconds`) | `maxDataPoints=5000`, `prevInterval=60`, `nextInterval=0`, `readRawData=true`, `isRegexp=false`. | Overrides P-BEAST defaults (`maxDataPoints=100`, `isRegexp=true`, downsampling). | Please confirm these P-BEAST query parameters are appropriate for the testbed/P1 P-BEAST server. |
| **A6** | `daq2/server.py` (`LAST_N_MAX_CHUNKS`, `LAST_N_LOOKBACK_DAYS`) | When `get_state_transitions` or `get_rc_commands` is called with `last_n=N` and no `start`/`end`, finds the partition's newest archived point in 1 `prevInterval` call (up to **365 days** back) and walks backwards up to **12 chunks** (2h each), jumping over empty archive gaps. | Avoids empty searches when a partition has been idle for weeks/months while bounding total P-BEAST requests. | Are 365 days max lookback and 12 chunks appropriate bounds for P-BEAST? |
| **A7** | `daq2/series.py` (`MAX_STALENESS`), `daq2/server.py` (`RUN_STALENESS`) | Treats a P-BEAST series value as unknown if the last publication is older than **5 minutes** (`MAX_STALENESS`), or **2 hours** for run/LHC parameters (`RUN_STALENESS`), and checks `showAllUpdates` during `RUNNING`. | Avoids carrying an old archived value across silent archive gaps. | Should `MAX_STALENESS` be 5 minutes, or should DAQ-2 return the last published value with its exact publication timestamp and no staleness cutoff? |
| **A8** | `daq2/validation.py` (`CACHE_TTL_SECONDS`) | Caches `getPartitionNames` and `getClassNames` for **5 minutes** (300 s) for case-insensitive input validation. | Avoids repeated metadata HTTP calls on every tool invocation. | Is a 5-minute TTL acceptable, or should validation query live every time (TTL = 0)? |
| **A9** | `daq2/freshness.py` (`FRESH_SEARCH`, `LAG_CHECK`) | Probes `initial.DdcFloatInfo.value.LHC.BeamEnergy` up to 60 days back to estimate archive lag. | Distinguishes "not archived yet" from "no data". | Is `LHC.BeamEnergy` the right heartbeat series for checking archive freshness, or is there an official P-BEAST metadata endpoint? |
| **A10** | `daq1/server.py` & `daq2/server.py` (`RCStateInfo.transitionTime`) | Returns the raw numeric `transitionTime` published by `RCStateInfo` (e.g. `27490`, `222740`) **without** attaching a unit. | Observed live in Webis and P-BEAST, but the IS attribute does not carry a unit in P-BEAST. | Please confirm whether `RCStateInfo.transitionTime` is in milliseconds (ms) across all controllers. |
| **A11** | `TriggerState.triggerStatus` & `HoldTriggerInfo` (NOT wrapped in a dedicated tool yet) | Verified live in P-BEAST (`ATLAS.TriggerState.triggerStatus.RunCtrl.TriggerState` returns integer values `1`, `2`; `ATLAS.HoldTriggerInfo` has `causedBy`, `causedByString`, `reason`, `reasonString`). | Needed for *"Is trigger on hold?"* / *"Since when is trigger on hold?"*, but integer enum meanings are not self-describing in P-BEAST. | Please confirm the exact enum mapping of `TriggerState.triggerStatus` (e.g. which integer means ON_HOLD vs ACTIVE) and which `RunParams.HoldTrigger-*` object(s) are authoritative before we add a trigger-hold tool. |
| **A12** | Out-of-membership / ignored applications (NOT wrapped yet) | Observed `Setup.*` in Webis and `EnabledResource` / `InfoResource` in P-BEAST, but full membership rules live in Configuration (OKS). | Needed for *"Any relevant application not up but ignored (out of membership)?"*. | Which exact IS/P-BEAST objects (or OKS Configuration API) should be treated as authoritative for membership status? |

---

## 2. Verified Shifter-Questions Coverage (`provided/expert-shifter-questions(1).xlsx`)

Every question from the Run Control shifter list was checked directly against the live CERN Webis and P-BEAST APIs:

| Shifter Question | Supported Now? | Verified IS / P-BEAST Source or Other DAQ Service Required |
|---|---|---|
| *Is initial partition RUNNING? / Is initial partition in error state?* | **Yes (DAQ-1)** | `get_run_state("initial")` -> `RunCtrl.DefaultRootController` (`state`, `fault`, `errorReasons`, `badChildren`). |
| *What is the status of ATLAS partition?* | **Yes (DAQ-1)** | `get_partition_overview("ATLAS")` / `get_run_state("ATLAS")`. |
| *Is data recording disabled in my partition?* | **Yes (DAQ-1)** | `get_run_info(partition)` -> `RunParams.RunParams.recording_enabled`. |
| *Why is the RunControl tree in error now?* | **Partial (DAQ-1) + ERS** | `get_controllers(partition, only_faults=True)` gives `fault`, `errorReasons`, `badChildren` from `RunCtrl.*`. Detailed error logs require **ERS**. |
| *Why is the RunControl busy? / Why can't I stop ATLAS?* | **Partial (DAQ-1/DAQ-2) + ERS** | `get_controllers(..., only_busy=True)` / `get_controllers_at(..., only_busy=True)` reports which controllers have `busy=true` and `currentTransitionName`. Deeper root cause requires **ERS**. |
| *Which application took longer in executing the last command/transition?* | **Yes (DAQ-1/DAQ-2)** | `get_controllers` / `get_controllers_at` compares raw `RCStateInfo.transitionTime` across `RunCtrl.*` (unit pending confirmation in A10). |
| *Was the partition in Running state on date dd/mm/yyyy at hh.mm?* | **Yes (DAQ-2)** | `get_state_at(partition, time, timezone)`. |
| *When was the last command sent to the RootController? / What are the last 10 commands sent and when?* | **Yes (DAQ-2)** | `get_rc_commands(partition, last_n=10)` reads archived `RCStateInfo.lastTransitionName` & `lastCmdName` with timestamps. *(Live IS does not publish send timestamps.)* |
| *When did the last run start / when was the last run stopped?* | **Yes (DAQ-1 & DAQ-2)** | Live IS: `get_run_info` (`timeSOR`, `timeEOR`). P-BEAST: `get_state_transitions(partition, last_n=...)` & `get_rc_commands(partition, last_n=...)` *(note: P-BEAST rejects `readSeries` on `time`-typed `RunParams.timeSOR`/`timeEOR` with `data type time is not supported`)*. |
| *Who sent the last command to the RootController?* | **No (Other Service)** | Verified live: `RCStateInfo.lastCmdFull` & `lastTransitionFull` XML contain no sender/user field. Requires **Run Control logs / ERS / Access Manager**. |
| *Is the RootController alive?* | **Partial (DAQ-1) + PMG** | IS shows whether `RunCtrl.RootController` is published and its `is_updated` time; true OS process liveness (PID/process status) requires **PMG** (not involved for now). |
| *Is trigger on hold? / Since when?* | **Pending A11 (DAQ-2)** | `TriggerState.triggerStatus` & `HoldTriggerInfo` exist in P-BEAST; waiting on supervisor confirmation of enum values (A11) before adding a dedicated tool. |
| *Any relevant application not up but ignored (out of membership)?* | **Pending A12 (Configuration/OKS)** | Requires **Configuration (OKS)** or confirmed IS `Setup`/`EnabledResource` rules (A12). |
| *Can I put out of membership / restart application X now?* | **No (Operational Decision)** | Read-only IS/P-BEAST agents cannot authorize or advise operational interventions (requires **Configuration/OKS + Run Control + shift procedures**). |
| *What is the status of application X (RunCtrl, Setup, PMG)?* | **Partial (DAQ-1)** | `get_controllers(partition, name_contains="X")` gives `RunCtrl` status; `read_is_object` can read `Setup`; **PMG** is excluded for now. |

---

## 3. Removed Unverified Features (Do Not Re-Add Without Explicit Approval)

The following items were removed on `testing` because they relied on unverified assumptions or were outside the current deliverables:

1. **Combined IS + P-BEAST MCP server (`assistant/`):** Removed — DAQ-1 (IS/Webis) and DAQ-2 (P-BEAST) are now strictly separate MCP servers and agents.
2. **PMG error-chain diagnostics (`trace_error_chain`):** Removed — PMG is not involved for now.
3. **Meaning Layer & heuristic rules:** Removed `get_taking_data_*`, `get_problem_*`, `get_stable_beams_*`, `get_rate_anomalies` (unverified 10% median dip rule), `get_incident_timeline`, `summarize_period`, `explain_tdaq_term`, and ROS Grafana tools. If operational rules are desired in a future phase, exact definitions must first be confirmed by the ATLAS TDAQ team.
4. **Live IS staleness heuristic (`STALE_AFTER_S = 3600`):** Removed — DAQ-1 now reports exact IS states alongside `is_updated` / `is_updated_time` without overriding `running` based on an assumed 1-hour threshold.
5. **Silent `partition="ATLAS"` defaults:** Removed everywhere — every partition-scoped tool requires an explicit partition and asks the user when none is provided.

---

## 4. Model Selection & Reproducibility Questions

1. **Target CERN AI Gateway models:** Which models currently hosted on `https://aigw.cern.ch/` (e.g., `gpt-oss-20b`, Qwen family models) should be included in the Deliverable 2 consistency and performance benchmark?
2. **Batch-inference consistency:** Even with `temperature=0` and `seed=0`, CERN IT AI Gateway batch inference can still produce slightly different outputs across identical prompts. Should we report multi-run exact-match and tool-sequence consistency rates across N repeats (implemented in `benchmarks/run_benchmark.py`) and compare gateway models side by side?
