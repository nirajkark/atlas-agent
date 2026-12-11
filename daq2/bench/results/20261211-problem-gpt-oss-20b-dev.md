# Test set run: gpt-oss-20b, split dev, 1 repeat(s)

After adding get_problem_at and get_problem_periods (problem = the top run controller's fault
flag, with its error reasons and bad children; the run state is not a problem). Compared with the
taking-data run (101/106): problem 6/11 -> 11/11, all now answered from the fault flag with
get_problem_at, including the one whose answer is "unknown". Before the run, the tool alone
agreed with the answer key on all 18 problem questions (dev and held-out).
The grounding check flagged 8 answers: all are wrong zone labels on times in side details
(CET for summer dates, one wrong UTC label); the main answers are right and the judge does not
check side details. Still to fix (upgrade plan E6).

2026-12-11 18:23; P-BEAST replayed from bench/fixtures; LLM live.

**106/106 passed**

| category | passed |
|---|---|
| clash | 20/20 |
| control | 7/7 |
| lhc | 9/9 |
| problem | 11/11 |
| rate | 11/11 |
| run | 6/6 |
| service | 3/3 |
| state | 22/22 |
| transitions | 8/8 |
| unanswerable | 9/9 |

Tool calls outside the recorded data (not_recorded): 0
Answers with a value no tool returned (grounding check): 8 (0 of them failed)

## Failures

