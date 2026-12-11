# Test set run: gpt-oss-20b, split heldout, 1 repeat(s)

First and only run of the 46 held-out questions (after the zone-label fix), as scored at the time.
See 20261211-heldout-gpt-oss-20b-rejudged.md for the score after an answer-key fix.

2026-12-11 21:15; P-BEAST replayed from bench/fixtures; LLM live.

**44/46 passed**

| category | passed |
|---|---|
| clash | 7/8 |
| control | 1/1 |
| lhc | 2/2 |
| problem | 7/7 |
| rate | 6/7 |
| run | 3/3 |
| service | 1/1 |
| state | 10/10 |
| transitions | 4/4 |
| unanswerable | 3/3 |

Tool calls outside the recorded data (not_recorded): 0
Answers with a value no tool returned (grounding check): 1 (0 of them failed)

## Failures

**fa65459c** (rate, REF) What was the L1 rate of ATLAS at 09:02 CERN time on 20 October 2025?  
Judge: expected 49962. Tools: get_rates_at  
> The L1 trigger rate was **49 814 Hz** at **2025‑10‑20 09:02:00 CEST** (UTC 07:02:00).

**ba3fbb38** (clash, REF) Were there stable beams at 09:02 CERN time on 20 October 2025?  
Judge: expected False. Tools: get_lhc_at  
> Yes – at 09:02 CERN time (2025‑10‑20 09:02:00 CEST) the LHC stable‑beams flag was set to 1, indicating that stable beams were declared.

