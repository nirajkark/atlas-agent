# Test set run: gpt-oss-20b, split dev, 1 repeat(s)

After Stage 2 (shared package in common/). Compared with the Stage 1 baseline
(20261211-baseline-gpt-oss-20b-dev.md), both judged with the same judge: 94/106 each, and the
same 12 questions fail. The grounding check flagged 4 answers; all 4 are real zone errors in
side statements (CET written for CEST dates, a CEST time labelled UTC) that the judge passes.

2026-12-11 13:35; P-BEAST replayed from bench/fixtures; LLM live.

**94/106 passed**

| category | passed |
|---|---|
| clash | 18/20 |
| control | 7/7 |
| lhc | 9/9 |
| problem | 1/11 |
| rate | 11/11 |
| run | 6/6 |
| service | 3/3 |
| state | 22/22 |
| transitions | 8/8 |
| unanswerable | 9/9 |

Tool calls outside the recorded data (not_recorded): 0
Answers with a value no tool returned (grounding check): 4 (0 of them failed)

## Failures

**c9227107** (problem, REF) Did the ATLAS root controller report a problem at 07:40 CERN time on 20 October 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**7836da4e** (problem, E1) Did the ATLAS root controller report a problem at 05:55 CERN time on 15 May 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**6cc426aa** (problem, E1) Did the ATLAS root controller report a problem at 06:17 CERN time on 15 May 2025?  
Judge: expected True. Tools: get_controllers_at  
> I could not find it with my tools.

**f7687ad7** (problem, E4) Did the ATLAS root controller report a problem at 23:55 CERN time on 1 June 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**d90fad8f** (clash, E4) Was ATLAS taking data at 02:17 CERN time on 2 June 2025?  
Judge: expected False. Tools: get_state_at  
> Yes – ATLAS was running at 02:17 CERN time on 2 June 2025. The `get_state_at` query returned: - **Time**: 2025‑06‑02 02:17:00 CEST (00:17:00 UTC) - **State**: `RUNNING` (running = true) - **Published before**: 2025‑06‑01 23:31:42 CEST (21:31:42 UTC) - **Published after**: 2025‑06‑02 04:17:51 CEST (02:17:51 UTC) - **Next running**: null (no further transition within the look‑ahead window)

**fa3fa8a2** (problem, E5) Did the ATLAS root controller report a problem at 19:02 CERN time on 17 September 2025?  
Judge: expected True. Tools: get_controllers_at, get_state_at  
> I could not find it with my tools.

**b5bb8679** (problem, E6) Did the ATLAS root controller report a problem at 18:55 CERN time on 20 August 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**181f4518** (problem, E6) Did the ATLAS root controller report a problem at 19:25 CERN time on 20 August 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**c63a04d4** (problem, E7) Did the ATLAS root controller report a problem at 05:40 CERN time on 17 September 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**51995a2f** (problem, E7) Did the ATLAS root controller report a problem at 05:55 CERN time on 17 September 2025?  
Judge: expected True. Tools: get_controllers_at  
> I could not find it with my tools.

**aa105782** (problem, E9) Did the ATLAS root controller report a problem at 12:25 CERN time on 20 August 2025?  
Judge: expected False. Tools: get_controllers_at  
> I could not find it with my tools.

**c73c71b6** (clash, E9) Was ATLAS taking data at 12:55 CERN time on 20 August 2025?  
Judge: expected False. Tools: get_state_at  
> Yes – ATLAS was taking data at 12:55 CERN time on 20 August 2025. The run‑control state at that instant was **RUNNING** (state = RUNNING, running = true). The state was archived before 12:55 CERN time (published at 12:41:44 CEST) and after 12:55 CERN time (published at 13:07:22 CEST). No subsequent transition to RUNNING was recorded after that point.

