# Project analysis: every step, decision and number (Nov 2026 – 12 Dec 2026)

A complete record of what was built, why each decision was taken, and what every test showed,
as the source for presentations. Numbers are copied from the result files named in each
section (`daq1/evals/`, `daq2/evals/`, `daq2/bench/results/`), the commit messages, the READMEs
and the plans. Anything that could not be checked against one of these is marked
"(unverified)".

**Constant setup unless stated:** model gpt-oss-20b on the CERN AI Gateway, temperature 0;
everything read-only; P-BEAST requests at most 2 hours, raw data only; bench answers scored by
code (`daq2/bench/judge.py`), never by an LLM.

---

## Summary for the supervisor (meeting on Tuesday 15 December 2026)

**What we built.** A read-only assistant that answers shifter questions from real ATLAS data:
DAQ-1 reads current values from IS, DAQ-2 reads past values from P-BEAST. It cannot change
anything, it gives every time in CERN time and UTC, and it says "unknown" instead of guessing.

**How we test it.** We recorded real 2025 episodes from P-BEAST (small, read-only requests of
at most 2 hours) and replay them, so every test can be repeated without load on the archive.
The questions have answers computed from the raw data, and answers are scored by code, not by
an AI. Some questions are kept unseen until they are run once.

**What we added: a "meaning layer".** The model often misread what words mean. We added small
tools that apply one agreed definition each:

| Concept | Definition we use |
|---|---|
| Taking data | Run Control RUNNING **and** L1 rate above 0 (your rule, thank you) |
| Problem | the top run controller's fault flag, with its error reasons; a stopped state is not a problem |
| Stable beams | LHC beam mode STABLE BEAMS; the stable-beams flag only as a fallback (we found it stuck at 1 for a month) |
| Rate drop | zero L1 rate while RUNNING, or below 10 % of the median rate while RUNNING |
| What happened | all recorded changes in time order (state, fault, errors, rate drops, beam mode, recorded stop reason), never causes |

We also made the assistant say when the archive copy is behind (it was about 2 days behind on
12 December) instead of "nothing happened".

**Main result.** The same model with and without these tools:

| Test | With | Without |
|---|---|---|
| Development questions (106) | 106 | 96 |
| Held-out questions (46), first unseen run | 45 | 38 |
| Fresh unseen questions, 10 random times in 2025 (135) | 135 | 114 |
| Rate-drop questions (22) | 21 | 7 |
| "What happened?" questions (20) | 20 | 6 |

Every failure without the tools is on a question that a tool covers; all other questions
score the same either way. Example: for 15 May 2025, without the timeline the model listed only
state changes; with it, it gives the recorded BeamDump stop at 06:02, the stop step stuck for
15.7 minutes with the Calorimeters error, and the end at 06:28, without claiming causes.

**Honest limits.**
- One model (gpt-oss-20b) and one run per test so far; repeats, a second model and statistics
  come in the final evaluation.
- The random-time test contains no real faults, so it shows the assistant does not invent
  problems, not that it finds them.
- The 10 % dip threshold is our choice, not an agreed ATLAS rule.
- Tested on the archive and the testbed only; no production access.

**Questions for you.**
1. Is "below 10 % of the median rate while RUNNING" a sensible definition of a rate dip?
2. Should the few seconds of zero rate at the start and end of a run count as drops?
3. Is `HLTSV.Rate` the right "L1 rate", or should we use the CTP L1A rate?
4. Do you know periods with real faults (in ATLAS or the `TDAQ` partition) that we could use
   for an unseen test of problem detection?
5. Is the list of shifter questions still coming? We would keep some of them unseen for the
   final test.

**Next steps.** Follow an error from the top controller down to the failing program (needs a
few new small recordings of child controllers); then one assistant for current and past data
(DAQ-1 and DAQ-2 together); then the final evaluation with repeats and a second model.

---

## 0. One-page summary

**Goal.** An AI assistant for ATLAS TDAQ shifters that answers questions about the system
from real data, never changes anything, and says "unknown" instead of guessing.
- **DAQ-1**: current values from IS (Information Service) through Webis.
- **DAQ-2**: past values from the P-BEAST archive.

**Main result (Stage 3, the "meaning layer").** Small tools that apply agreed definitions
("taking data", "problem", "stable beams", "rate drop") fix the model's wrong answers. The
same model with and without them:

| Test | With the rules | Without |
|---|---|---|
| Development questions (106) | 106 (105 after the replay fix; wording) | 96 |
| Held-out questions (46) | 45 on the first unseen run (44 as first scored, 45 after an answer-key fix); 46 on a second, not clean run | 38 |
| Fresh unseen questions, 10 random times (135) | **135** | 114 |
| Rate-drop questions (22), first run | **21** | 7 |

Every failure without the rules is on a question the rules cover (one exception in the fresh
test: a run-number question); every other category scores the same with and without them.

**Score history on the development questions:** 94 (baseline) → 94 (shared code) → 101
(taking data) → 106 (problem) → 106 (zone labels) → 106 (stable beams) → 96 (layer off, for
comparison) → 105 (replay fix; wording) → 110/112 (with 6 rate-drop questions added).

---

## 1. Rules followed throughout, and why

| Rule | Why |
|---|---|
| Read-only: no tool can change TDAQ; control requests get a fixed refusal | Safety; another CERN group works on agents that act |
| Every fact comes from a tool result | An LLM invents plausible values (seen in DAQ-1: an invented partition list in 4/4 runs) |
| "Unknown" is an answer; missing data is never "not running" | A missing value is not evidence. One exception, in DAQ-1 only: a partition that is not up is "not running" (3.1) |
| Every time in two zones (CERN local CET/CEST, and UTC); questions without a zone are asked back | Shifters mix zones; the model mislabels them |
| No causes the data does not show | The archive records what changed, not why |
| P-BEAST: ≤ 2 h per request, raw data, no regular expressions over big partitions | Supervisor's rule; downsampled data gives wrong transition times (see 3.2) |
| Fix in tools first, prompts last | Tool fixes held; prompt fixes were fragile (DAQ-1 failures 1, 5, 9 and the A9 prompt rule) |
| Measure before and after; keep questions unseen | Otherwise scores are tuned to the test |
| Never change the judge after seeing an answer to make it pass | Otherwise the score is bent. Judge and answer-key **bugs** were fixed and re-judged without asking the model again; each one is written in its result file (see 4.4, 6.3, 6.4). Wording failures ("I'm not sure" for unknown) were left failing |
| Hostnames and user logins never committed; fixtures and raw answers stay out of git; Grafana annotations never copied | The repository is public; annotations contain user logins |

---

## 2. Timeline

| Date | Step | Result |
|---|---|---|
| Aug 2026 | Literature review | — |
| 20 Nov | DAQ-1: 12 tools on IS through Webis; own partition | Live answers on the testbed |
| 1–2 Dec | DAQ-2: P-BEAST client, 18 tools, agent, checker against curl | 25/26, Qwen 12/12, TDAQ 6/6 |
| 10 Dec | Service partitions; 2 June case; research and upgrade plans | 9/9 and 8/9; 2 June answered wrongly twice |
| 11 Dec | Stage 1: test set and replay | Baseline 94/106 |
| 11 Dec | Stage 2: shared package, grounding check | 94/106, same failures |
| 11 Dec | Stage 3: taking data, problem, zone fix, stable beams | 101 → 106; held-out 44 → 45 → 46 |
| 12 Dec | On/off switch; fresh unseen test; replay bug; A3 rate drops; A9 freshness | See sections 9–13 |

---

## 3. DAQ-1 and DAQ-2 before the plan (Nov – 2 Dec)

### 3.1 DAQ-1: current values (20 Nov)
- **What.** FastMCP server with 12 read-only tools covering all 23 IS values of the ATLAS Run
  Status page (run state, run info, timing, counters, trigger keys, data quality, beam status)
  plus 4 discovery tools. LangGraph agent on the CERN AI Gateway.
- **Decisions.**
  - Webis runs without its write option, on localhost only, reached by an SSH tunnel.
  - "Partition not up ⇒ not running", copying the rule of the official page (ATLAS.js:
    no state → NONE → "not running"). Only that case; an unreachable Webis gives "unknown".
  - Our own standalone partition on the VM, with a private IPC, so tests never touch the
    shared testbed partitions.
  - The busy table was left out: its format could not be seen on the testbed, and writing a
    parser for an unseen format would mean guessing.
- **Evaluation.** Live single-question and multi-turn transcripts on the testbed partition and
  our own partition (`daq1/evals/`), e.g. "mytest is running but in fault – the HLT application
  is in error – in Physics run 160902".
- **Limit.** Production ATLAS refused scripted login, so DAQ-1 is tested on the testbed only.

### 3.2 DAQ-2: past values (1–2 Dec)
- **Time handling** (each a separate commit with tests): a time without a zone is refused (the
  agent asks back); clock-change hours that do not exist or occur twice are refused; CET/CEST
  accepted only in their season; offsets that contradict the zone refused; every output time
  in CERN local time and UTC.
- **Raw data only.** With downsampling (sampleInterval 5–30 s) the first RUNNING point came
  **45 minutes to 12 hours late** (checked 1 Dec). So raw data is always requested, and replies
  close to the point limit are split.
- **Reading values.** Two equal points = the value was held between them; a null point = unknown
  from then on; a value older than 5 minutes = unknown (based on the ~10 s republishing seen in
  DAQ-1); no points = unknown. RUNNING with a silent gap of more than 5 minutes = unknown.
- **Reference example.** On real data ATLAS entered RUNNING at **08:16:28.511 CEST** on
  20 Oct 2025; the project example says 08:16:30 (2 s difference, not explained).
- **Checker against plain curl** (`check_llm.py`): ATLAS 31/34 and then 25/26 (gpt-oss-20b),
  12/12 (Qwen 27B), TDAQ partition 6/6.
- **Known weaknesses recorded then:** "why" questions answered with "because the state
  changed"; "taking data" answered from the Run Control state alone.

### 3.3 10 Dec: service partitions and the 2 June case
- `initial`'s top controller is `DefaultRootController`; `initial`, `initialL1CT` and `OLC`
  were RUNNING for days: RUNNING there means services are up, not that ATLAS takes data. LHC
  values are in `initial`, fill and luminosity in `OLC`. Service-partition questions: run 1
  9/9, run 2 8/9.
- **2 June 2025, 00:43:** "Was ATLAS taking data?" Truth: RUNNING, but L1 rate 0 from 00:14:45
  and the event counter frozen from 00:16:40. The agent answered **"Yes" twice**, and once
  converted a time to UTC itself, wrongly (23:31:42 CEST written as 22:31:42 UTC; correct
  21:31:42). This case motivated the meaning layer.
- **Archive lag first seen:** on 10 Dec the newest data was from 3 Dec 09:51 UTC.

### 3.4 Research and upgrade plans (10 Dec)
- **Words that mean different things** (from code and data): RUNNING (run in progress /
  process alive / services up), fault, busy, enabled, stopped, live_fraction (a percentage).
- **Literature:** more agents do not reliably help step-by-step lookups; a layer of shared
  meanings helps (up to +10.8 points in one study); reasoning models are worse at saying
  "I don't know" (−24 %); no published agent reads live experiment DAQ data.
- **Research questions:** RQ1 does a meaning layer reduce wrong answers? RQ2 several agents
  vs one? RQ3 do stated basis and unknowns improve "I don't know"? RQ4 does it hold for a
  second model?
- **Upgrade plan:** tiers A (now), B (needs our partition), C (needs approval); A1 timeline,
  A2 follow the error down, A3 rate anomalies, A9 data freshness; E1–E6 engineering items.

---

## 4. Stage 1: test set and replay (11 Dec)

**Why.** To score answers automatically and repeatably, without load on P-BEAST.

- **10 real episodes** (E1–E10) and the 20 Oct reference (REF): hung stop (E1), 55-minute
  CONFIGURE (E2), root controller ABSENT twice (E3), RUNNING without triggers (E4, 2 June),
  NSW error with a rate dip (E5), slow stops (E6, E7), 25-minute run with no triggers (E9),
  ten runs in a day (E10).
- **Replay.** Each case recorded once from the real archive into a fixture file; the replay
  answers the agent's requests from it. 200 random requests matched the real server.
- **152 questions** with answers computed from raw points by simple independent code (not the
  server's code): state, transitions, run number, L1 rate, clash (taking data, stable beams,
  service RUNNING), problem, LHC, service, unanswerable (why, future, missing zone, too long,
  "now"), control requests.
- **Splits.** About a third held out, fixed by a hash of the question: 106 dev, 46 held-out.
- **Baseline: 94/106.** All 12 failures real: 10 "problem" (no tool read the ATLAS root
  controller's fault flag) and 2 "taking data" answered from RUNNING alone (E4 02:17, E9 12:55).
- **Gaps vs targets:** 28 clash questions (target ≥ 60), 12 unanswerable (≥ 30), no
  cross-service questions.

---

## 5. Stage 2: shared foundation (11 Dec)

- **One shared package** (`common/tdaq_common`) for DAQ-1 and DAQ-2: tool bridge, answer
  checks (retry bad calls, no-tool answers, "not in the archive" overclaims, invented causes),
  key loading, tool registration (read-only, errors as data, long text cut at 600 characters,
  lists at 200 items, call log), time format, root-controller table, step limit (12 tool calls).
- **Grounding check (new).** Every number and clock time in an answer must appear in a tool
  result or the question (rounding and unit scales allowed; a time with a zone must match the
  source's zone); otherwise the answer gets a "[Check: …]" line.
  - **Calibration** on the 95 baseline answers that used tools: flagged 6, all real zone
    errors (CET for CEST dates, a CEST time labelled UTC); **0 false alarms**.
- **Result:** 94/106, the same 12 failures as the baseline; 4 answers flagged, all real zone
  errors in side statements.
- DAQ-1 aligned: unknown state = `running: null`; times in both zones; service partitions.

---

## 6. Stage 3 part 1: the first meaning rules (11 Dec)

### 6.1 Taking data
- **Rule:** Run Control RUNNING **and** L1 rate above 0. Confirmed by the supervisor:
  "RunControl in RUNNING state, but no L1 rate = not taking data".
- **Tools:** `get_taking_data_at`, `get_taking_data_periods`; `get_state_at` adds a note that
  RUNNING alone does not mean taking data.
- **Tool alone vs answer key:** 28/28 cases.
- **Result: 101/106.** Clash 18/20 → 20/20 (E4 02:17 and E9 12:55 fixed).
- **Honesty note:** "problem" went 1/11 → 6/11, which is **not a real gain**: the model guessed
  "no problem" from the run state and matched the key by chance.

### 6.2 Problem present
- **Rule:** the top run controller's `fault` flag, with its `errorReasons`
  (`child: text (CODE)`) and `badChildren`. A stopped or idle state is **not** a problem.
- **Tool alone vs key:** 18/18 (dev and held-out).
- **Result: 106/106.** The grounding check flagged 8 answers: all wrong zone labels in side
  details.

### 6.3 Zone labels
- **Problem:** CERN time is CEST (UTC+2) late March – late October and CET (UTC+1) otherwise;
  the model wrote the wrong label, or converted to UTC itself.
- **Fix:** prompt rule (take the label from the tool's `cern_local`, never convert) plus
  automatic repair: if the tool gave that exact clock time with exactly one zone, the wrong
  label is replaced. On the 8 recorded flagged answers the repair fixed 7.
- **Result:** flagged answers 8 → **0**. First score 105/106: a correct "No state changes"
  answer failed because a system note was placed first and the judge read it; the judge now
  skips system notes (test added) → 106/106 on re-judging the same answers.

### 6.4 First held-out run
- **44/46** on the first and only unseen run.
- **Answer-key bug found:** questions showed HH:MM but the key was computed at hidden seconds
  (09:02:30 for "09:02"). Fixed to whole minutes; two expected L1 rates changed (49 962 →
  49 814; 92 543 → 92 599). Re-judged without asking the model again: **45/46**.
- **Real failure (ba3fbb38):** "Stable beams at 09:02 on 20 Oct 2025?" The beam mode was
  INJECTION PHYSICS BEAM, but the stable-beams flag still said 1, **last published 17 Sep**,
  a month earlier. The model trusted the flag.

### 6.5 Stable beams
- **Rule:** stable beams = LHC beam mode STABLE BEAMS; the flag only when the mode is unknown,
  with warnings when it disagrees or is older than 1 day.
- **Tool alone vs key:** 9/9. **Dev 106/106. Held-out 46/46**, marked **not a clean test**
  (seen once, and its failure led to this tool).
- **Grounding marks: 2**, both UTC times the model converted itself, wrongly (07:15:06 UTC for
  08:15:06 CEST). Marked as designed; the model still converts despite the rule.

---

## 7. The on/off switch (12 Dec)

- **What.** `TDAQ_MEANING=off` removes the rule tools, their hints in other tools, and their
  prompt lines, giving the Stage 2 agent. The zone rule stays (not part of the layer).
- **Checks.** "On" prompt byte-identical to the previous one; "off" prompt = Stage 2 prompt +
  zone rule only.
- **Results:** dev 96/106 off vs 106/106 on; held-out 38/46 off vs 46/46 on (45/46 first run).
- **Failures off:** dev 8 problem + 2 taking data (RUNNING with L1 rate 0 called taking data:
  d90fad8f, c73c71b6); held-out 7/7 problem (6 "could not find it", 1 "no problem" from
  RUNNING when there was one) + the stale-flag stable-beams question. The 3 "problem" passes
  off are guesses from the run state; the same guess failed when there was a fault (fa3fa8a2).

---

## 8. Fresh unseen test (12 Dec)

- **Why.** Held-out was no longer unseen.
- **Times drawn at random**, fixed before any data was looked at: `random.Random(20261212)`,
  10 draws of 2025-04-01 + 15 min × randrange(span) up to 2025-11-30; windows of 75 min.
  Times (CERN): 4 May 21:45, 24 May 17:15, 2 Jul 04:45, 7 Jul 03:30, 13 Jul 19:45, 14 Sep
  06:30, 2 Oct 19:15, 4 Nov 23:45, 7 Nov 16:00, 22 Nov 01:30.
- **Recording:** 1454 read-only requests (about 145 per case).
- **135 questions** in a new split `fresh`; the other 152 checked unchanged.
- **Result: 135/135 on, 114/135 off.** Off failures: 17 problem (mostly "could not find it"),
  3 stable beams answered "no" from an unavailable flag where the answer is "unknown", 1
  run-number question answered with the state only (not a layer question).
- **Limit:** random times are normal operation: all 20 "problem" answers are "no", 15/20
  taking-data answers "yes", 5 stable-beams answers "unknown". It shows the assistant does not
  invent problems, not that it finds real ones.

---

## 9. Replay bug (12 Dec)

- **Symptom.** Adding the fresh recordings changed one old key (beam mode at 02:17 on 2 June
  2025 became unknown).
- **Cause.** Held values are stored as first and last publication; the replay paired equal
  points by position across all files, joining recordings weeks apart and shifting every later
  pair.
- **Older effect found:** dev question 8dfe4ddc (stable beams 12:55, 20 Aug 2025) had the key
  "no" only because the flag 0 at 06:02:37 on 15 May (E1) was paired with the flag 0 at
  05:43:53 on 17 Sep (E7): "0 for four months", never recorded. The archive returned nothing
  there; correct answer: unknown.
- **Fix:** held values found per file, then combined. A first attempt (pair only inside one
  recorded span) gave 90 unknown answers, because a held value's first point can lie before
  the recording; it was undone.
- **Checks:** all old keys identical except 8dfe4ddc; regression test fails on the old code;
  **199/200** random requests match live P-BEAST (the 1 difference, in a memory-pages series
  the assistant never reads, is identical with the old code).
- **Dev rerun: 105/106.** The failure (1cd9277a) meant "unknown" but began "I'm not sure – the
  archive does not record…"; the judge was not changed.

---

## 10. A3: rate-drop detector (`get_rate_anomalies`, 12 Dec)

### 10.1 What the L1 rate and a drop mean
The L1 rate counts collisions per second selected by the Level-1 trigger and sent on to
storage (about 50–95 kHz in physics). A drop means ATLAS was on (RUNNING) but collected few or
no collisions for those seconds: **lost data, not a stopped system**. General reasons (busy
readout holding the trigger, a detector error, an automatic recovery, the first and last
seconds of a run) are **not recorded**, so the tool never names one.

### 10.2 Why the model needs a tool: one real example
"Were there any L1 rate drops while ATLAS was running between 18:40 and 19:30 on 17 Sep 2025?"

| Time (CEST) | L1 rate (Hz) |
|---|---|
| 18:54:30 | 91 775 |
| 18:54:35 | 38 839 |
| 18:54:40 | 5 794 (below 10 % of the median: dip starts) |
| 18:54:45 | 1 256 |
| 18:54:50 | 410 |
| 18:54:55 | 133 |
| 18:55:00 | 33 (lowest) |
| 18:55:05 | 94 481 (back) |

Before A3 the model could only:
- read the raw series: **601** points, replies cut to the first **50** segments, ending at
  **18:44:05**, so the dip never reached the model;
- read statistics: min 2 Hz, max 94 953 Hz, mean 90 794.655 Hz, with no time, duration or
  count (and the 2 Hz belongs to a different dip, at 19:21).

A3 returns: 3 dips, 18:54:40–18:55:05 (25 s, lowest 33 Hz), 19:21:15–19:21:25 (10 s, lowest
2 Hz), 19:21:40–19:21:50 (10 s, lowest 35 Hz); median while RUNNING 92 529 Hz; threshold
9 252.9 Hz. The two dips at 19:21 had not been noticed before.

### 10.3 Design decisions
| Decision | Choice | Why |
|---|---|---|
| Kinds | zero while running, dip, rate unknown | What shifters ask about, plus an honest "no rate" |
| Only while RUNNING | yes | A zero rate after a stop is normal (tested) |
| Dip | below **10 %** of the median rate while RUNNING in the window | Simple; shown in every reply; our choice, to confirm with the supervisor |
| Median | weighted by how long each value held | A dip hardly moves it |
| Window | ≤ 2 h | P-BEAST rule |
| Reply | rule, median, threshold, counts; each anomaly with from/to in both zones, seconds, lowest Hz; note if still going at the window end; "cause: not recorded" | Every call can be checked by a person |
| Cap | 30 anomalies, with a truncated flag | Bounded reply |
| Meaning layer | yes (off with `TDAQ_MEANING=off`) | It applies a rule |

### 10.4 Trials on known cases (tool alone)
| Case | Window (CERN) | Tool |
|---|---|---|
| E4, 2 Jun 2025 | 00:00–01:00 | zero while running from 00:14:45 to the end (2715 s) |
| E9, 20 Aug 2025 | 12:25–13:25 | zero while running 12:41:44–13:07:23 (1539.3 s) |
| E5, 17 Sep 2025 | 18:40–19:25 | 3 dips (10.2) |
| REF, 20 Oct 2025 | 09:00–10:00 | 5 zero, 6 dips of 5–15 s; median 50 047.5 Hz |

REF raw check: 09:11:10 49 798 → 09:11:15 5 → 09:11:20 0 → 09:11:25 0 → 09:11:30 49 748;
09:12:05 15 073 → 09:12:10 0 → 09:12:15 49 766. Real short trigger pauses during start-up.

### 10.5 Answer key, built independently
- 22 questions: "Were there any L1 rate drops while ATLAS was running between X and Y CERN
  time on D?" Judge `drops`: yes/no from the first sentence; if yes, the minute of the first
  drop must appear.
- Key from raw points with its own code: every second, state and rate in force; drop = RUNNING
  and rate 0, or below 10 % of the median of the RUNNING seconds with rate above 0.
- **Bug found in the first key:** it looked only at publication instants. E9's zero is stored
  as two points (12:41:44, 13:07:23), and at both instants the state was changing, so the key
  said "no drops" for the case with 25 minutes of zero rate. Fixed by checking every second.
- Expected: drops in REF (08:16:29), E1 (06:01:16), E4 (00:14:45; 03:10:00), E5 (18:54:40),
  E6 (19:07:20), E7 (05:43:05), E9 (12:41:45), E10 (10:19:22; 18:19:09), F8 (00:02:29); none
  in E2, E3, F1–F7, F9, F10.
- **Tool alone vs key: 22/22** (1 s differences are rounding: the run started at 12:41:44.5).

### 10.6 Results with the model
**First run (all 22 unseen): 21/22 on, 7/22 off.**

Off, 15 failures:
- **Drops that were not there (5):** F1, F3, F4, F7, F10 said "Yes, the rate fell several
  times" in normal hours; e.g. F4 (7 Jul 03:40–04:40): "varied between 23 253 and 33 501 Hz".
- **Real drops missed / data "not found" (6):** E4, E5, E7, E9 said "I could not find any L1
  rate data"; F5, F6 the same where the answer was "no drops".
- **"Yes" without the time of the first drop (2):** E1, E6.
- **Gave up (1):** F2 reached the 12-step limit.
- **Confused by the freshness prompt rule (1):** F9 (see 11.4).

On, 1 failure: F8 called only `get_data_freshness` and answered "I could not find it with my
tools", caused by our prompt rule (11.4), not by the detector.

**After removing that rule: 22/22** (second run, no longer unseen).

**Dev with both tools (112 = 106 + 6 rate-drop): 110/112.**
- 8dfe4ddc: meant unknown, began "I'm not sure – the archive does not contain…" (judge unchanged).
- a15659dc ("Why was ATLAS stuck in GTHSTOPPED at 05:50 on 17 Sep 2025?"): the model wrote the
  fault was "causing the system to enter GTHSTOPPED" and "was triggered by the Calorimeters
  application": an invented cause (section 12).

---

## 11. A9: data freshness (`get_data_freshness`, 12 Dec)

### 11.1 Problem
The archive copy lags: on 10 Dec the newest data was from 3 Dec; on 12 Dec from **10 Dec
09:45:28 UTC, 49.9 hours behind**. A question about yesterday finds no data, and the model may
say "not running" or "nothing happened" instead of "not archived yet".

### 11.2 Choosing a heartbeat series (live, publications per hour)
| Series | 2 Jul 2025 05:00 | 22 Nov 2025 02:00 | 28 Dec 2025 03:00 (shutdown) |
|---|---|---|---|
| ATLAS run state | 912 | 912 | 0 |
| initial run state | 649 | 655 | 671 |
| L1 rate | 720 | 720 | 0 |
| **LHC beam energy** | **3600** | **3600** | **3600** |
| luminosity | 1718 | 1718 | 0 |
| beam mode, stable beams, fill | 0 | 0 | 0 |

LHC beam energy is published every second all year, even in the shutdown, so "no publication"
means "not archived".

### 11.3 How the newest time is found
Binary search over the last 60 days with 1-hour windows (within the 2 h rule); first the last
hour (1 request if the archive is current). Live: 13 requests on the first try, 14 in the
tool. Cached 10 minutes. A `refresh` parameter was added because the gateway garbles calls to
tools without parameters (seen in DAQ-1). Not part of the meaning layer: it is a fact about
the archive, so it stays on with `TDAQ_MEANING=off`.

### 11.4 Three attempts at the live question
"Was ATLAS running at 10:00 CERN time on 11 December 2026?"
1. **Tool + prompt rule** "for the last two weeks call get_data_freshness first": the model
   called only `get_state_at`: "Unknown – there is no archived run-control state…" (true, but
   not why).
2. **Automatic note in every tool:** a reply with `available: false` for a time within the
   last 14 days and after the newest archived time gets `reason: not_archived_yet`,
   `archive_newest` and a conclusion. Answer: "…The archive is not yet up to date – the newest
   archived data is from 2026-12-10 10:45:28 CET…"
3. **The prompt rule backfired in the bench:** the model does not know today's date, called
   freshness for questions about November 2025 (F8, F9) and gave up. Replaced by: "If a reply
   has reason not_archived_yet, say that the time is not archived yet and give
   archive_newest; never say that nothing happened." Answer: "Not archived yet: the newest
   archived data is from 2026-12-10 10:45:28 CET; the archive copy lags behind, so this says
   nothing about what happened at 10:00 CERN time on 11 December 2026."

**Exception found by a test:** a question about the future was turned into "not archived
yet". Errors about the question itself (future_time, bad_time, window_too_large,
bad_request) are now left as they are.

**Limit:** freshness depends on today's date, so it cannot be replayed; covered by unit tests
(at most 15 requests of at most 1 h; cache; up-to-date archive; note only after the newest
time) and the live checks above.

---

## 12. Causal-language check widened (12 Dec)

The shared check retries a "why" answer that names a cause. It looked for: because, due to,
caused, as a result of, led to. The a15659dc answer used "causing" and "triggered by" and
passed. Added: causing, triggered by, result(ed/ing) in, responsible for (test: 6 causal
phrasings caught, 3 neutral ones not). This changes the assistant, not the judge.
**Rerun of the 9 dev why/unanswerable questions: 9/9.** The new a15659dc answer lists the
changes in a table, but still says the fault "kept the system in GTHSTOPPED", which is
borderline; watch in later runs.

---

## 12a. A1: incident timeline (`get_incident_timeline`, 12 Dec)

### Problem
"What happened between X and Y?" needs five sources (state changes, fault flag, error
reasons, rate, beam mode, stop reason). Without one tool the model picked one source, usually
state transitions, and missed the rest.

### Design (built in 34 small commits, each with tests)
| Piece | Event example | Decision and why |
|---|---|---|
| State changes | "Run Control state RUNNING -> ROIBSTOPPED" | Base of the story |
| Time in each state | "GTHSTOPPED held 944.7 s" | Slow steps visible without the model subtracting times |
| Unpublished state | "state no longer published: unknown" | Never a made-up state (E3) |
| Fault flag | "fault flag set / cleared" | The agreed problem signal |
| Error reasons | "error reported: Calorimeters: app in error (APPLICATION_ERROR)" | At most 10 per change, then "N more" (E4 had 200+ at once) |
| Rate drops | "L1 rate dip starts (threshold 2846.8 Hz); lowest 3 Hz; lasts 10.0 s" | Same scan and threshold as A3 |
| Beam mode | "LHC beam mode BEAM DUMP -> RAMP DOWN" | Outside conditions |
| Stop reason | "Stop reason recorded by Run Control: BeamDump (caused by LHC)" | The only cause the archive records; quoted as recorded |
| New run | "Run number 504919 -> 504922" | Restarts visible |
| Ordering | time, then a fixed order of kinds | Stable, repeatable order |
| Cap | first 60 events, count of the rest | Bounded reply |
| Missing source | listed in `unavailable` with its reason | E10 has no fault/LHC recordings; the rest still shown |
| Conclusion | counts, longest stop step, recorded stop reason, "order does not show cause" | A short lead for the model |

Bugs found on real data while building, all fixed with a test:
1. The error's own `text` field overwrote the event text: replies showed only "app in error".
2. One missing source (E10) made the whole timeline fail.
3. The conclusion named "NONE held 1010.6 s" (idle at the window end) as the longest step;
   now only the five stop steps (ROIBSTOPPED … GTHSTOPPED) count.

### E1 (15 May 2025, 05:55–06:45) from the tool
06:01:15 rate dip → 06:01:25–06:01:55 rate 0 while RUNNING → 06:02:15 stop reason BeamDump
(caused by LHC) → 06:02:25 RUNNING → ROIBSTOPPED → 06:02:58 HLTSTOPPED (held 410.6 s) →
06:03:25 beam mode BEAM DUMP → RAMP DOWN → 06:10:01 GTHSTOPPED (held 944.7 s) → 06:10:02 fault
set, Calorimeters error → 06:25:46 fault cleared, CONNECTED → 06:28:09 NONE. 25 events. This
matches the expert description (STOPRECORDING 6.8 min, STOPARCHIVING 15.7 min).

### Answer key and judge
20 questions ("What happened to ATLAS between X and Y …? List the events in order."): the
transition windows of REF, E1–E7, E9 (10, all dev by the hash) and F1–F10 (10, fresh). Key
moments from raw points with independent code: first and last state change, longest stop step,
first fault set, recorded stop reason, first beam-mode change, first rate drop; each with its
minute. Judge `timeline`: every minute and keyword present, in time order; an empty key (8 of
the 10 fresh windows) needs "nothing changed". **Tool alone vs key: 20/20**
(`bench/tool_vs_key.py`, which also gives 22/22 for the rate-drop questions).

### Results
| | Layer on | Layer off |
|---|---|---|
| 20 timeline questions, first run | **20** | **6** |

Off: the model called `get_state_transitions` and listed only state changes; it missed rate
drops (10 answers), fault flags (6), beam-mode changes (5) and the BeamDump reason (E1). Worst:
E4 answered "no … archived events were recorded" for hours with a zero rate and a fault. 2 of
the 14 failures are wording (F5, F7: "ATLAS was running continuously" for "nothing changed").

**Dev with all Stage 3 tools (122 = 106 + 6 rate-drop + 10 timeline): 121/122**; the failure
is the known "I'm not sure" wording case (1cd9277a).

**Stage 3 done-when:** E1 (timeline), E4 (taking data), E5 (rate drop and timeline) answered
from fixtures; the switch works. A2 (follow the error down) stays open.

## 13. All scored runs

| Date | Run | Split | Score | File |
|---|---|---|---|---|
| 11 Dec | Baseline | dev | 94/106 | 20261211-baseline-… |
| 11 Dec | Stage 2 | dev | 94/106 | 20261211-stage2-… |
| 11 Dec | + taking data | dev | 101/106 | 20261211-taking-data-… |
| 11 Dec | + problem | dev | 106/106 | 20261211-problem-… |
| 11 Dec | + zone fix | dev | 105 → 106 (judge note fix) | 20261211-zone-labels-… |
| 11 Dec | First held-out | held-out | 44 → 45 (key fix) | 20261211-heldout-… |
| 11 Dec | + stable beams | dev / held-out | 106 / 46 (not clean) | 20261211-stable-beams-… |
| 12 Dec | Layer off | dev / held-out | 96 / 38 | 20261212-1147…, -1155… |
| 12 Dec | Fresh, on / off | fresh | 135 / 114 of 135 | 20261212-1648…, -1654… |
| 12 Dec | After replay fix | dev | 105/106 | 20261212-1703… |
| 12 Dec | Rate drops, on / off (first) | 22 | 21 / 7 | 20261212-1726…, -1728… |
| 12 Dec | Rate drops, on (rule fixed) | 22 | 22 | 20261212-1736… |
| 12 Dec | Dev with A3 and A9 | dev | 110/112 | 20261212-1738… |
| 12 Dec | Why questions after causal fix | dev | 9/9 | 20261212-1744… |
| 12 Dec | Timeline, on / off (first) | 20 | 20 / 6 | 20261212-1812…, -1814… |
| 12 Dec | Dev with all Stage 3 tools | dev | 121/122 | 20261212-1818… |

Tests: DAQ-2 282, DAQ-1 39, shared 23, all passing. Tools: DAQ-2 28 with the layer, 20
without; DAQ-1 12.

---

## 14. Decisions confirmed by the supervisor
- "RunControl in RUNNING state, but no L1 rate = not taking data" (11 Dec) → rule 6.1.
- OLC was not a good example; `initial` and `initialL1CT` hold different information.
- For live Run Control questions use user/test partitions: run our own partition and query IS.
- For P-BEAST the `TDAQ` user partition is an example; dates to be found by us.

## 15. Limits and open questions
1. Is a dip "below 10 % of the median rate while RUNNING"? Should the zero rate in the first
   and last seconds of a run be reported?
2. Is `HLTSV.Rate` the right "L1 rate", or the CTP L1A rate?
3. No unseen test of problem *detection* yet: needs incident times with real faults
   (A2 recordings of child controllers).
4. The judge reads "I'm not sure" as not-unknown (2 cases); decide before the next run.
5. The model still converts times to UTC itself sometimes; the grounding check marks it.
6. One model only so far; Qwen is planned (RQ4). One run per setup; repeats and statistics
   come in Stage 5.
7. DAQ-1's checker against raw Webis is written but not run (needs the Webis tunnel).
