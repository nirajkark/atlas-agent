# Test set run: gpt-oss-20b, split dev, 1 repeat(s)

After adding get_stable_beams_at and get_stable_beams_periods (stable beams = LHC beam mode STABLE
BEAMS; the flag only when the mode is unknown, with warnings when it disagrees or is stale).
The grounding check marked 2 answers: both give a UTC time the model converted itself, wrongly
(07:15:06 UTC for 08:15:06 CEST); the main answers are right. The mark works as intended; the
model still converts against the prompt rule.

2026-12-11 21:40; P-BEAST replayed from bench/fixtures; LLM live.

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
Answers with a value no tool returned (grounding check): 2 (0 of them failed)

## Failures

