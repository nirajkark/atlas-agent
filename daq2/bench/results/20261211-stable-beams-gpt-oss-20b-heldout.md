# Test set run: gpt-oss-20b, split heldout, 1 repeat(s)

Second run of the held-out questions, after the stable-beams tool. NOT a clean test: the held-out
set was run once before (20261211-heldout-gpt-oss-20b*.md) and its one real failure (stale
stable-beams flag) led to this tool. The other 45 questions passed both times.

2026-12-11 21:42; P-BEAST replayed from bench/fixtures; LLM live.

**46/46 passed**

| category | passed |
|---|---|
| clash | 8/8 |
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
Answers with a value no tool returned (grounding check): 0 (0 of them failed)

## Failures

