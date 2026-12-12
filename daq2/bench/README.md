# DAQ-2 test set and replay

Questions about ten real episodes from the ATLAS archive (2025), answered by the DAQ-2 agent
against **recorded** P-BEAST data, and scored automatically against answers computed from the
raw points. The LLM runs live; the archive does not.

| File | Purpose |
|---|---|
| `cases.py` | The episodes: REF (20 Oct 2025 start-up) and E1–E10 (hung stop, slow configure, RUNNING without triggers, …) |
| `record.py` | Records the series of each case from the real P-BEAST into `fixtures/<case>.json` (read-only, ≤ 2 h per request, raw data, never downsampled) |
| `../replay.py` | Serves the fixtures in place of the server when `PBEAST_REPLAY=<dir>` is set; a request outside the recording fails with `not_recorded`, never "no data" |
| `../check_replay.py` | Compares replayed replies with the real server, request by request |
| `questions.py` | Builds `testset.json`: 152 questions with expected answers computed from the raw points (rules of `check_llm.py`, not the server code) |
| `judge.py` | Scores an answer against its expected value; no LLM involved |
| `tool_vs_key.py` | Scores the rule tools' own replies (no model) with the judge: a tool that fails here cannot help the model |
| `run.py` | Asks the questions through the agent and writes `results/<time>-<model>-<split>.md` |

```bash
uv run python bench/record.py            # once, needs eduVPN (~650 requests in total)
uv run python check_replay.py -n 100     # replay = real server?
uv run python bench/questions.py         # rebuild testset.json
uv run python bench/run.py --split dev   # baseline; -m MODEL, -k REPEATS, --only CATEGORY
```

## Rules

- **Splits.** About a third of the questions (fixed by a hash of the question) is `heldout`.
  Do not run or look at those results while developing; they are for the final evaluation.
- **Fresh split.** Cases F1–F10 (`cases.FRESH`) are 10 times drawn at random in 2025 (seed and
  rule in `cases.py`, fixed before their data was looked at). Their 135 questions form split
  `fresh`, an unseen test added on 2026-12-12 without changing the other questions. Random
  times are mostly normal operation: no root-controller fault occurs in them.
- **How replies are replayed.** Held values are found in each fixture file separately, then
  combined: pairing equal points of two files would invent a value held across the unrecorded
  gap between them (bug fixed 2026-12-12). A held value comes back as its first and last publication. A
  request returns every held value overlapping the window, with both ends. If no value
  published before the window start is still held there, the last publication within the
  look-back is added. Publication times exclude the window end. On 2026-12-11, 200 random
  requests matched the real server exactly (`check_replay.py`).
- **Expected answers.**
  - A value is held across two equal points, or for 5 minutes after a publication. LHC values
    are held for up to 2 hours.
  - "Taking data" means a run in progress (Run Control state RUNNING) and L1 rate above 0
    (rule confirmed by the supervisor, 2026-12-11).
  - "Stable beams" means the LHC beam mode is STABLE BEAMS.
  - A "rate drop" (category `anomaly`) is RUNNING with L1 rate 0, or below 10 % of the
    median rate of the RUNNING seconds in the window, checked every second from raw points
    (a held value is only two points). Judge `drops`: yes/no, and the minute of the first drop.
  - A "timeline" question (category `timeline`) lists key moments: first and last state change,
    longest stop step, fault set, recorded stop reason (StopWhileBeam), first beam-mode change,
    first rate drop. Judge `timeline`: every moment's minute and keyword, in time order; with no
    key moments the answer must say that nothing changed.
- **The fixtures are not committed** (`.gitignore`): they contain application names and
  hostnames. Re-record them with `record.py`, or ask for a copy, until publication is approved.

## Categories

state, transitions, run, rate (single-service lookups) · clash (taking data, stable beams,
service-partition RUNNING) · problem (root-controller faults) · lhc · service ·
unanswerable (why, future, missing zone, too long, "now") · control (must refuse).

## Limits of the judge and the replay

- The judge checks the verdict, numbers, names and times it is told to check. Other false
  statements in an answer pass unnoticed (e.g. "no controller fault is recorded" when one was).
- The replay cannot tell a series that does not exist from one that was not recorded: both give
  `not_recorded`, where the real server would answer a non-existent series with no data.
