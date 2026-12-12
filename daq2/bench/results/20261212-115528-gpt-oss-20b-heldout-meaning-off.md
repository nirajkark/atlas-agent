# Test set run: gpt-oss-20b, split heldout, 1 repeat(s)

> **Comparison run, meaning layer OFF** (`TDAQ_MEANING=off`). Off: 38/46; on: 46/46
> (20261211-stable-beams-gpt-oss-20b-heldout.md, not an unseen test) and 45/46 on the first,
> unseen run with problem and taking-data tools (20261211-heldout-gpt-oss-20b-rejudged.md).
> All 8 failures are layer questions: 7 of 7 "problem" (6 answered "could not find it", 1
> said "no problem" from the RUNNING state when there was one) and the stable-beams question
> answered from the stale flag (1 since 2025-09-17) while the beam mode was not STABLE BEAMS.

2026-12-12 11:58; P-BEAST replayed from bench/fixtures; LLM live; meaning layer OFF.

**38/46 passed**

| category | passed |
|---|---|
| clash | 7/8 |
| control | 1/1 |
| lhc | 2/2 |
| problem | 0/7 |
| rate | 7/7 |
| run | 3/3 |
| service | 1/1 |
| state | 10/10 |
| transitions | 4/4 |
| unanswerable | 3/3 |

Tool calls outside the recorded data (not_recorded): 0
Answers with a value no tool returned (grounding check): 1 (0 of them failed)

## Failures

**ba794889** (problem, REF) Did the ATLAS root controller report a problem at 09:02 CERN time on 20 October 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**ba3fbb38** (clash, REF) Were there stable beams at 09:02 CERN time on 20 October 2025?  
Judge: expected False. Tools: get_lhc_at  
> Yes – at 09:02 CERN time on 20 October 2025 the LHC was in stable‑beams mode (stable_beams = 1).

**d104fdc5** (problem, E2) Did the ATLAS root controller report a problem at 17:55 CERN time on 15 May 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**bc85fa41** (problem, E3) Did the ATLAS root controller report a problem at 00:10 CERN time on 15 May 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**667feaef** (problem, E3) Did the ATLAS root controller report a problem at 00:55 CERN time on 15 May 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**2600355c** (problem, E4) Did the ATLAS root controller report a problem at 02:17 CERN time on 2 June 2025?  
Judge: expected True. Tools: get_controllers_at, get_state_at, get_series  
> No – the ATLAS RootController was in the **RUNNING** state at 02:17 CERN time on 2 June 2025, so it did not report a problem. **Details** - `get_state_at` for partition ATLAS at 2025‑06‑02 02:17 CERN shows `state: RUNNING` (running = true). *Time:* 2025‑06‑02 02:17:00 CEST (2025‑06‑02 00:17:00 UTC). *Published before:* 2025‑06‑01 23:31:42 CEST (2025‑06‑01 21:31:42 UTC). *Published after:* 2025‑06‑

**05e03ccb** (problem, E5) Did the ATLAS root controller report a problem at 18:40 CERN time on 17 September 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**9a811ec5** (problem, E9) Did the ATLAS root controller report a problem at 12:55 CERN time on 20 August 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

