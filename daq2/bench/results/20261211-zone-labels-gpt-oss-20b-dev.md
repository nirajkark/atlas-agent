# Test set run: gpt-oss-20b, split dev, 1 repeat(s)

After the zone-label fix: answers get a wrong CET/CEST/UTC label corrected when the tool gave that
exact clock time with one zone only, and the prompt says to take the label from cern_local.
Compared with the problem run: answers with a value no tool returned 8 -> 0.
Scored 105/106 first. The one failure was a correct answer ("No state changes were recorded")
that also said "the archive contains no transitions", so the "not in the archive" note was put
in front and the judge read the note. The judge now skips system notes as it skips the [Check:]
line (test added); re-judged without asking the model again: 106/106.

2026-12-11 18:35; P-BEAST replayed from bench/fixtures; LLM live.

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
Answers with a value no tool returned (grounding check): 0 (0 of them failed)

## Failures

