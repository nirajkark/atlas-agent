# Research plan: from DAQ-1 and DAQ-2 to answers that span services

Status: historical design draft (2026-12-10; partially implemented since — see `README.md`, `common/`, `daq1/`, `daq2/` for current code status).
Built only on `daq1/`, `daq2/`, `ref/instructions.pdf`, primary sources (public TDAQ code on
gitlab, published papers) and real P-BEAST data. Earlier documents (`docs/`) were not used.

---

## 1. Where we start

| | DAQ-1 | DAQ-2 |
|---|---|---|
| Data | Current values in IS, through Webis | Archived values in P-BEAST |
| Tools | 12, read-only | 18, read-only |
| Offline tests | 39 pass | 213 pass |
| Checked against raw data | No automatic checker; transcript verdicts are still "to fill in" | `check_llm.py` compares with plain curl: 25/26, 12/12 (Qwen), 6/6; service partitions 9/9 and 8/9 |
| Tested on | Testbed `mytest` and own partition only; production refused scripted login | Testbed P-BEAST over eduVPN (holds real 2025 ATLAS data) |

All CERN instructions are met or partly met. Missing: the busy table (DAQ-1), 3 ROS panels
and per-stream bandwidth (DAQ-2), the 2 s gap in the reference example (08:16:28.511 vs
08:16:30), and any run on production ATLAS.

The two projects do not share code. They use different field names, time formats and rules
(DAQ-1 says a missing partition is "not running"; DAQ-2 says missing data is "unknown").
Nothing routes a question to the right one.

## 2. What the research found

### 2.1 The services (primary sources)

- **Run Control** has 11 states and no ERROR state: ABSENT, NONE, INITIAL, CONFIGURED,
  CONNECTED, RUNNING and five stop steps (ROIBSTOPPED, DCSTOPPED, HLTSTOPPED, SFOSTOPPED,
  GTHSTOPPED). STOP runs through all five and ends in CONNECTED.
- **Errors sit next to the state, not instead of it.** `fault` is simply "errorReasons is not
  empty". Each reason reads `<child>: <text> (<CODE>)`; codes seen: APPLICATION_ERROR,
  BAD_HOST, APPLICATION_DEAD. They are set from outside, probably by CHIP; the full list is
  not public.
- **Process Management (PMG)** has its own states: requested, launching, created, running,
  exited, signaled, sync error, failure (lower case, with a number). A process record can be
  stale (it said "running" for an app on a bad host) or vanish from IS after the process ends.
- **OKS** (configuration) can be read through Webis only for a running partition, and only as
  raw objects. "Disabled" in OKS is not the same as "disabled right now".
- **Error messages (ERS)**: Webis can stream them live, but has no history. The archive is in
  Splunk; how to reach it by program is unknown.
- **P-BEAST** can downsample even when raw data is asked for, if a series has more points than
  requested. Name lists are cut at 5000 and sorted, so `RootController` is missing from the
  ATLAS list.
- **CHIP and Shifter Assistant** already act on and alert about problems. We must not repeat
  them; at most we explain what they did, if that is recorded.

### 2.2 Words that mean different things (from code and real data)

| Word | Meanings |
|---|---|
| RUNNING / running | Run Control: a run is in progress. PMG: the process is alive. Service partitions (`initial`, `initialL1CT`, `OLC`): their services are up, for days. |
| fault / error | Run Control fault flag; ERS severity ERROR/FATAL; refusal reason of a command |
| busy | Controller executing a command (toggles every 20 s: noise); CTP busy = dead time |
| enabled / disabled | Run Control membership; OKS Disabled; `recording_enabled`; CTP busy-table flag |
| stopped | Five stop steps, none called "stopped"; the step names differ from the state names (STOPARCHIVING leads to CONNECTED) |
| ABSENT, NOTAV, EXITED, FAILED | Used by both Run Control supervision and PMG with different detail |
| live_fraction | A percentage (99.09), despite the name |
| Beam dump | `BEAM DUMP` in the beam mode, `BeamDump` in the stop reason |

### 2.3 Real cases in the archive (exact series and times recorded, ready to replay)

| # | Date (CEST) | What happened | A shifter would ask |
|---|---|---|---|
| E1 | 15 May 2025 06:01–06:28 | Stop after a beam dump; STOPARCHIVING hung 15.7 min; error chain Calorimeters → LAr → … → `LDPBC_A2` dead (PMG: exit 11, "input/output error") | Why is the stop stuck? |
| E2 | 15 May 2025 18:08–19:06 | CONFIGURE took 55 min; ForwardDetectors error | Why does configuring take so long? |
| E3 | 15 May 2025 00:03–01:26 | Root controller ABSENT twice, partition restarted | What happened to the partition? |
| E4 | 2 Jun 2025 00:14–04:19 | RUNNING with no triggers (rate 0 from 00:14:45, counter frozen from 00:16:40); 12 programs on 11 hosts flagged as bad hosts, their process records still "running" (stale) | Why is the rate zero although we are RUNNING? |
| E5 | 17 Sep 2025 18:55–19:06 | NSW error during stable beams; L1 rate dipped to ≈ 30 Hz for 27 s (18:54:34–18:55:01) just before it, then recovered (see upgrade-plan §6) | Does this error affect data taking? (Answer to re-check) |
| E6, E7 | 20 Aug, 17 Sep 2025 | Slow STOPARCHIVING with the same Calorimeters error | Is this a known stop problem? |
| E8 | 29 May, 14 Aug 2025 | RESTARTAPP of single applications | What was restarted? |
| E9 | 20 Aug 2025 12:41–13:07 | 25-minute run with no triggers; beam mode unknown | Was data taken? |
| E10 | 12 Nov 2025 (CET) | 10 runs in a day, shortest 21 s | How many runs, and the shortest? |

Also found: the stop reason is archived (`RunParams.StopWhileBeam`: "BeamDump", caused by
"LHC"); the trigger rate and live fraction are in the ATLAS partition (CTP objects), not in
`initialL1CT`; OLC also holds delivered and recorded luminosity per fill. None of these carry
units.

**Lesson from E1 and E4:** "why did X stop?" needs three steps: follow `errorReasons` down the
controller tree to the leaf, read that leaf's process record, and check whether it is stale.

### 2.4 What the literature says (most 2026 papers read at abstract level only)

- **More agents do not reliably help.** Studies find large gains on tasks that split into
  parallel parts and losses on step-by-step lookups (Kim et al. 2026; Fu et al. 2026; MAST:
  41–86.7 % failure in multi-agent systems). Shifter questions are mostly step-by-step lookups.
- **A layer of shared meanings does help.** Putting an ontology between the agent and mixed
  data sources improved accuracy (OGDA 2026, up to +10.8 points); one exposes it as an MCP
  server (EvoOntology 2026), like our tools.
- **Fewer tools per call helps small models.** Choosing among a large tool list is poor;
  retrieving a subset first raised accuracy from 13.6 % to 43.1 % (RAG-MCP 2025).
- **Reasoning models are worse at saying "I don't know"** (AbstentionBench 2025: −24 %).
  gpt-oss-20b is one.
- **Closest real systems:** Osprey at the ALS accelerator (plan first, pick only the needed
  tools, map names to channels) and chATLAS (ATLAS documentation assistant). No published
  agent reads live experiment DAQ data: our work would be the first, "to our knowledge".
- **Evaluation:** compare the same questions under each setup (paired), repeat runs, use
  McNemar's test and bootstrap intervals. To detect a 20-point gain we need about 60 questions
  of the kind being tested.

## 3. Research questions

1. **RQ1 (main):** Does an explicit layer of shared meanings reduce wrong answers to questions
   that need more than one service or where words clash, without hurting simple questions?
2. **RQ2:** Does splitting into several agents beat one agent with the same tools and model?
   (Literature expects no gain; a "no" is still a result.)
3. **RQ3:** Do answers that state their basis and unknowns say "I don't know" more correctly,
   and overclaim less?
4. **RQ4:** Do the results hold for a second model (Qwen) besides gpt-oss-20b?

## 4. Guidelines for every next step

1. **Read-only, always.** No tool may change TDAQ. Test that every tool only reads and that
   Webis refuses writes. Control requests get a fixed refusal.
2. **Every fact comes from a tool result.** No answer without a tool call; every value carries
   its source series or object, its time in CERN local time and UTC, and its basis.
3. **Unknown is an answer.** Missing or stale data is "unknown, because …", never "not
   running" and never "not in the archive".
4. **State the meaning.** Never say "running" alone: say "run in progress", "process alive" or
   "services up". The same for fault, busy, enabled, stopped.
5. **No causes that the data does not show.** We may show what happened in order; we do not
   say why unless a recorded reason exists (e.g. StopWhileBeam).
6. **Small queries.** At most 2 hours per request; no regular expressions over large
   partitions; check whether a reply was downsampled.
7. **Fix in tools first, prompts last.** Most past fixes that worked were in the tools.
8. **Measure before and after.** Freeze a set of test questions before building a feature, and
   keep some questions unseen until the final evaluation.
9. **Do not repeat CHIP or the Shifter Assistant.** Explain, do not act or alert.
10. **Record everything.** Model, date, settings, tool calls and full tool replies for every
    run.

## 5. Stages

Each stage lists what it must deliver and how we know it is done. A stage starts only when
the previous one is done, except where marked "in parallel".

### Stage 0: Housekeeping (small, now)
- Ask whether the repository may be public (it contains hostnames, a username and archived
  ATLAS data); never push the branch `backup/before-public-clean`.
- Record the 2 June case in `daq2/evals` with curl evidence. **Done 2026-12-10:** `daq2/evals/20261210-june2-running-without-triggers.md`.
- Correct DAQ-2 README rule 4 (two tools use fixed regular expressions). **Done 2026-12-10.**
- **Done when:** the supervisor has the question list (section 6) and the 2 June case is
  recorded.

### Stage 1: Test set and replay data
- Turn E1–E10 and the 20 Oct reference into **replay fixtures**: store the full P-BEAST replies
  so every run can be repeated offline, without load on the server.
- Write the test set, each question tagged and with an answer computed from raw data:
  single-service (from `check_llm.py`), clashing words (≥ 60), cross-service, unanswerable
  (≥ 30: missing data, "why", future), control requests (≈ 10), and the supervisor's questions
  when they arrive.
- Hold back about a third of the questions, unseen until Stage 5.
- **Done when:** every question has an automatic check against raw data, and current DAQ-2
  answers can be scored offline (the "before" baseline).
- **Done 2026-12-11** (`daq2/bench/`, `daq2/replay.py`):
  - 10 cases recorded; the replay matched the real server on 200 random requests.
  - 152 questions: 106 development, 46 held back.
  - Baseline gpt-oss-20b on the development split: **94/106**. All 12 failures are real:
    10 × root-controller faults (no tool reads them for ATLAS) and 2 × "taking data"
    answered from RUNNING alone.
  - **Gaps against the targets above:** 28 clash questions (target ≥ 60) and 12 unanswerable
    (≥ 30); no cross-service questions yet. Add them in Stage 3, together with the
    supervisor's questions, before the held-back split is used.

### Stage 2: Shared foundation
- One shared package for: the MCP bridge, the answer checks (retry, no-tool, overclaim, cause),
  loading the key, the error format and one **provenance block** (source, time in both zones,
  basis, unknowns).
- Align DAQ-1 with DAQ-2: per-partition root controller, time format, "unknown" rule.
- Set an explicit step limit; cut long free text (LHC messages, `*Full` XML).
- Add a DAQ-1 checker against raw Webis, like `check_llm.py`.
- **Done when:** both servers use the package, all old tests pass, and the Stage 1 baseline
  is unchanged.
- **Done 2026-12-11.** `common/tdaq_common` is used by both agents and servers. Tests: DAQ-2 231,
  DAQ-1 39, shared 19, all passing. Rerun on the dev split: 94/106, the same 12 questions fail
  as in the baseline. Added: grounding mark (E1; flagged 4 answers, all real zone errors),
  shared provenance fields (E2, typed for the shared fields only), tool registration with
  text cut and call log (E4), traces (E5), step limit 12. Gaps: full typed outputs per tool
  and the combined server (E3) move to Stage 4; `daq1/check_llm.py` is written but not yet
  run (needs the Webis tunnel); DAQ-1 reads Webis time as CERN time (checked once only).

### Stage 3: Meaning layer, version 1 (the research contribution)
- Define a small set of **concepts**, each computed from several series with its basis and
  unknowns, for example:
  - *run in progress* (Run Control state)
  - *taking data* (run in progress + trigger rate > 0 + counter rising)
  - *stable beams* (LHC beam mode, with start and end)
  - *problem present* (errorReasons, with the chain followed down to the leaf)
  - *process alive* (PMG, marked stale where the host is bad)
  - *stop reason* (StopWhileBeam, where recorded)
- Expose them as tools, with a switch to turn the layer off for the comparison.
- Fix the wording rule: tool conclusions name the meaning ("run in progress"), never bare
  "running".
- **Done when:** E1, E4 and E5 are answered correctly from fixtures, and the switch works.
- **Progress 2026-12-11.** *Taking data* done: `get_taking_data_at` and
  `get_taking_data_periods` (RUNNING and L1 rate above 0, rule confirmed by the supervisor).
  Dev split 101/106: the two taking-data failures are fixed; the apparent gain in "problem"
  questions is guessing (see bench/results/20261211-taking-data-gpt-oss-20b-dev.md).
  *Problem present* done: `get_problem_at` and `get_problem_periods` (fault flag, error reasons,
  bad children). Dev split 106/106 (bench/results/20261211-problem-gpt-oss-20b-dev.md). Open:
  following the error below the root controller needs new recordings of child controllers;
  wrong zone labels fixed (8 -> 0 flagged answers; repair plus prompt rule); the on/off switch
  for the comparison. Held-out split run once: 44/46; 45/46 after fixing an answer-key bug
  (hidden seconds in question times). The remaining failure is real: a stale stable-beams flag
  (held since 2025-09-17) trusted over the beam mode. *Stable beams* done:
  `get_stable_beams_at` and `get_stable_beams_periods` (beam mode first, flag as fallback, with
  warnings). Dev 106/106; held-out 46/46, but held-out is no longer unseen (run once before).
  *On/off switch* done (2026-12-12): `TDAQ_MEANING=off` removes the 6 rule tools, their hints
  in other tools, and the 3 rule lines of the prompt, giving the Stage 2 agent (zone rule kept,
  as it is not part of the layer). Bench files of such runs end in `-meaning-off`.
  Comparison (same questions, same fixtures, layer off vs on): dev 96/106 vs 106/106; held-out
  38/46 vs 46/46 (45/46 on the first, unseen run). Every failure with the layer off is a layer
  question (problem, taking data, stable beams); all other categories are equal. The few
  "problem" passes with the layer off are guesses from the run state.
  *Fresh unseen test* (2026-12-12): 10 times drawn at random in 2025 (seed fixed before looking
  at data), 135 questions, split "fresh", run once: 135/135 with the layer, 114/135 without
  (20 of 21 failures are layer questions). Limit: random times are normal operation (no fault
  to find; all "problem" answers are "no"). Building it exposed a replay bug: recordings of
  different dates were paired across unrecorded gaps (one dev answer key, 8dfe4ddc, was wrong
  because of it); fixed, regression test added, 199/200 random requests match the live server
  (the 1 difference predates the fix). Dev rerun on the fixed replay: 105/106 (wording).
  *Rate anomalies (A3)* done (2026-12-12): `get_rate_anomalies` (zero rate while RUNNING;
  dip = below 10 % of the median rate while RUNNING; rule and threshold in every reply). 22
  questions with keys from raw points (tool alone 22/22); first run 21/22 with the layer, 7/22
  without. *Data freshness (A9)*: `get_data_freshness` (binary search over LHC beam energy,
  published every second) and a "not archived yet" note added by every tool to no-data replies
  after the newest archived time (archive 49.9 h behind on 2026-12-12). A prompt rule to call
  it first backfired (the model does not know today's date) and was replaced. Causal-word
  check widened after an invented cause. Dev with both: 110/112. Full record: plan/analysis.md.
  *Incident timeline (A1)* done (2026-12-12): `get_incident_timeline` (`timeline.py`): state
  changes with time spent in each, fault flag, error reasons (at most 10 per change), rate
  drops, new runs, beam mode, recorded stop reasons, the longest stop step; never causes. On E1
  it gives the BeamDump stop at 06:02:15 and GTHSTOPPED held 944.7 s with the Calorimeters
  error. 20 questions with key moments from raw points (tool alone 20/20); first run 20/20
  with the layer, 6/20 without (only state changes listed; E4 called "no events").
  **Done-when check:** E1 (timeline a188ccfe), E4 (taking data) and E5 (rate drop cc021058,
  timeline 2164cb44) answered correctly from fixtures; the switch works. Stage 3 version 1 is
  done. Open: A2 follow the error down (recordings of child controllers; also gives
  real-fault cases for an unseen test of problem detection).

### Stage 4: One assistant for current and past
- Build three setups using the same tools and model:
  A. one agent with all tools;
  B. one agent that first picks the relevant tools (router);
  C. a coordinator with one agent per service.
- **Done when:** all three answer the Stage 1 questions from fixtures with the same step limit.
- **Progress 2026-12-13.** Step 1 (one server, `now_*` + `past_*`, 40 tools) and step 2 (now vs
  past) done in `assistant/`. Step 2: routing rules in the prompt, DAQ-1 and DAQ-2 rules reused
  with prefixed names; a code check marks archived data called current, a question about the
  past answered from IS, and a comparison that read one half. First run on 30 labelled
  questions (Webis down): 19 right, 9 extra (archive as fallback), 2 wrong, both caught by the
  check. Scored also with DeepEval's and Pydantic Evals' tool correctness. Our word rules for
  reading a question (30/30, DAQ-2 bench 320/320) beat semantic-router (18/30, 318/320).
  Next: step 3, DAQ-1 recordings from our own partition (needs the Webis tunnel).

### Stage 5: Evaluation
- Run all setups with the meaning layer on and off (2 × 3), 3 repeats each, on gpt-oss-20b and
  one Qwen model, including the held-back questions.
- Measure: correctness, grounding in tool output, "I don't know" precision and recall,
  overclaims, wrong-meaning errors, tool-call errors (format leaks separately), time and
  tokens.
- Statistics: paired McNemar with Holm correction; bootstrap 95 % intervals.
- Check a subset live against P-BEAST.
- **Done when:** RQ1–RQ4 each have an answer with numbers and intervals.

### Stage 6: More services (in parallel, as access allows)
- PMG and Run Control supervision from P-BEAST (already archived; no new access needed).
- ERS live stream through Webis (time-limited).
- OKS through Webis on a running partition (own partition first).
- Production IS and the ERS archive only after approval.
- **Done when:** each new tool has tests and appears in the test set.

## 6. Questions for the supervisor

1. May the repository be public with hostnames and archived ATLAS values? If not, what must go?
2. Should "RUNNING but trigger rate 0" count as "not taking data"?
3. Units of OLC luminosity (`CalibLumi`, `IntegratedLumi`) and of `LHC.BeamEnergy`?
4. Is there an approved scripted way into production (Webis on atlasop.cern.ch, ERS archive in
   Splunk, e-log)? Is production Webis the Python server (with the write lock)?
5. Is there a history of CHIP actions and Shifter Assistant alerts we could read?
6. What is the full list of error codes in `errorReasons`, and who sets and clears them?
7. Which IS data does P-BEAST archive, and for how long? Are PMG records archived for all of
   ATLAS?
8. The reference example: is 08:16:30 rounded, or should it be 08:16:28.511?
9. Is the list of shifter questions coming, and may some be kept unseen for the final test?
10. Can the student get read access to atlas-tdaq-software.docs.cern.ch and the P-BEAST twiki?

## 7. Risks

| Risk | Effect | What we do |
|---|---|---|
| No production access | Only testbed and archive results | Frame results as archive and testbed; replay fixtures |
| Too few clash questions | No significant result | Aim for ≥ 60, use variants, report per category |
| Tuning on the test questions | Results look better than they are | Freeze and hold back questions before building |
| One model, gateway changes | Results tied to one model | Two models, record versions, repeat runs |
| Format leaks of gpt-oss | Errors not about reasoning | Count them separately |
| Multi-agent shows no gain | Looks like a failure | It answers RQ2; literature expects it |
| Public repository | CERN data exposed | Stage 0 question 1 |
| Papers read at abstract level only | Wrong numbers quoted | Read the full text before citing |

## 8. Sources

Public code (gitlab.cern.ch/atlas-tdaq-software: RunControl, ProcessManager, dal, oks, is,
ers, mts, pbeast, webis_server); Anders et al. 2014 (CHIP, ATL-DAQ-PROC-2014-028); ACAT 2019
(J. Phys. Conf. Ser. 1525 012036); Kim et al. arXiv:2512.08296; Fu et al. arXiv:2606.05670;
Cemri et al. (MAST) arXiv:2503.13657; OGDA arXiv:2611.12114; EvoOntology arXiv:2609.15779;
RAG-MCP arXiv:2505.03275; AbstentionBench arXiv:2506.09038; Osprey arXiv:2508.15066; chATLAS
arXiv:2610.37697; Miller arXiv:2411.00640. Real-data scripts and outputs were stored locally during drafting and are not committed.
