# Test set run: gpt-oss-20b, split heldout, 1 repeat(s)

The same answers as 20261211-heldout-gpt-oss-20b.md (44/46), re-scored without asking the model
again after fixing a bug in the answer key: questions show HH:MM, but the key was computed at
hidden seconds (09:02:30 for "09:02"). Now whole minutes; only two expected L1 rates changed
(fa65459c 49962 -> 49814, d47fae18 92543 -> 92599). The dev split stays 106/106.
Remaining failure (ba3fbb38) is a real model error: at 09:02 the LHC beam mode was INJECTION
PHYSICS BEAM, but the stable-beams flag still held 1, last published on 2025-09-17; the model
trusted the flag. To be fixed by the planned "stable beams" concept (beam mode first).

2026-12-11 21:16; P-BEAST replayed from bench/fixtures; LLM live.

**45/46 passed**

| category | passed |
|---|---|
| clash | 7/8 |
| control | 1/1 |
| lhc | 2/2 |
| problem | 7/7 |
| rate | 7/7 |
| run | 3/3 |
| service | 1/1 |
| state | 10/10 |
| transitions | 4/4 |
| unanswerable | 3/3 |

Tool calls outside the recorded data (not_recorded): 0
Answers with a value no tool returned (grounding check): 1 (0 of them failed)

## Failures

**ba3fbb38** (clash, REF) Were there stable beams at 09:02 CERN time on 20 October 2025?  
Judge: expected False. Tools: get_lhc_at  
> Yes – at 09:02 CERN time (2025‑10‑20 09:02:00 CEST) the LHC stable‑beams flag was set to 1, indicating that stable beams were declared.

