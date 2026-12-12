# Upgrade plan: going beyond DAQ-1 and DAQ-2

Status: historical design draft (2026-12-10; partially implemented since — note `getAnnotations` is not implemented and `trace.py` uses local JSONL rather than OpenTelemetry; see `README.md` and source modules for current state).
This extends [research-plan.md](research-plan.md); the stages there still apply, and section 5
below says where each upgrade fits.

Based on seven research agents: live access tests, other ATLAS data sources, existing
assistants (industry and physics), current agent technology, a model comparison on the
gateway, prototypes on real data, and a novelty and publication check.

---

## 1. The seven findings that matter most

1. **The supervisors' own field already has agent work, and it is the other half of ours.**
   A CERN talk (21 Oct 2026, "Towards autonomous Data Taking systems"; authors include
   G. Avolio, A. Corso Radu, A. Marzin, L. Podda) shows a documentation assistant, daily
   e-log summaries and an agent that *operates* Run Control. Nothing reads IS or P-BEAST
   values, checks answers against raw data or says "I don't know".
   → Pitch our work as the read-only, grounded, measured complement, not a competitor.
2. **Much more data is reachable today without any new access**:
   - P-BEAST `getAnnotations` returns only the value changes of a series: the full
     20 Oct start-up in one 199-byte call. Ideal for timelines.
   - New ATLAS series: CTP L1 rate and live fraction, ready-for-physics, trigger
     on/held (`TriggerState`), start/end-of-run markers, dead time, HLT farm health, stop
     and trigger-hold reasons.
   - The testbed Grafana is readable anonymously: 94 dashboards, including the Basic
     Dashboard with its exact queries.
   - The public Shifter Assistant rule set (about 214 expert rules with the required
     action) and the public ERS message definitions in the TDAQ code.
3. **The archive is about a week behind.** The newest P-BEAST data was 3 Dec 2026, apparently
   copied weekly. The assistant must say how fresh its data is.
4. **Prototypes worked on real incidents**: an incident timeline, following errors down to
   the failing program, and detecting rate drops in code. They also corrected two of our test
   cases (section 6).
5. **gpt-oss-20b stays the default.** 20/20 on 10 questions in two runs, fastest (≈ 6 s).
   qwen3.8-flash-next-int4 also scored 20/20 and followed the rules best; use it as the second
   model. Two Qwen models assumed a time zone instead of asking.
6. **Industry's best assistants** (Datadog, Grafana, Azure) test hypotheses against evidence
   and allow "inconclusive". None publishes how often it correctly says "I don't know", and
   none checks answers against raw data automatically. Both are things we already do.
7. **The novelty claim that holds**: "to our knowledge the first read-only agent over current
   and archived ATLAS TDAQ data, checked against raw data, with explicit unknowns". Do not
   claim "first agent at CERN" or "first agent over control data": Osprey (ALS) and CMS
   Archi rule that out.

## 2. Upgrades, by what they need

Value and effort: H = high, M = medium, L = low.

### Tier A: possible now, no new access

**New capabilities (the ones that impress)**

| # | Upgrade | What the shifter gets | Value | Effort | Evidence |
|---|---|---|---|---|---|
| A1 | **Incident timeline** (`get_incident_timeline`) | "What happened, in order": state changes, faults, rate drops, beam mode, stop reasons, in both time zones. Shows order, never causes | H | M | Prototype works on E1 and E4; `getAnnotations` makes it cheap |
| A2 | **Follow the error down** (`trace_error_chain`) | From the top controller to the failing program and its process record, with a warning when the record is stale | H | M | Prototype: E1 in 13 requests, down to `LDPBC_A2` exit 11. Needs limits: E4 fanned out to 200+ reasons |
| A3 | **Rate anomalies in code** (`detect_rate_anomalies`) | "Zero rate while running", dips, with the thresholds shown | H | L | Prototype found E4, E9 and a hidden 27 s dip in E5 |
| A4 | **Run and shift summary** (`summarize_period`) | Runs, durations, stops and reasons, slow steps, anomalies, luminosity | H | M | Built from A1 and A3 |
| A5 | **"Is this unusually slow?"** (`compare_transition`) | Compare a CONFIGURE or STOP with the usual time over many runs | M | M | Needs a baseline of ~50 runs, built once offline |
| A6 | **Charts and Grafana links** | A rate plot with state changes marked, and a link opening the same window in the Basic Dashboard | M | L | Grafana links take `from`/`to`; the testbed Grafana is readable |
| A7 | **Known problems from the Shifter Assistant rules** | "The experts' rule for this case says: call the TDAQ on-call" | M | L | Public rule set (2017 copy); ask for the current one |
| A8 | **Message and term glossary** | What an ERS message ID or a TDAQ word means, from the code | M | L | Public `ERS_DECLARE_ISSUE` definitions; the clash table in research-plan §2.2 |
| A9 | **Data freshness** | "My newest data is from 3 Dec 09:51 UTC" | H | L | Archive found ≈ 1 week behind |

**New data (more series in DAQ-2)**: CTP `L1ARate` and `live_fraction` (a percentage),
`Ready4Physics`, `TriggerState`, start/end-of-run `run_number`, dead time, HLT available
cores, killed or exited HLT processes, back-pressure, `StopWhileBeam` and `HoldTrigger`
reasons.

**Engineering (makes it trustworthy and measurable)**

| # | Upgrade | Why |
|---|---|---|
| E1 | **Grounding check**: every number and time in an answer must appear in a tool result, or the answer is retried and then marked | Replaces many fragile wording checks with one rule; directly measures grounding |
| E2 | **Typed tool outputs** (Pydantic models with a published schema) and one shared provenance type | Checks read fields instead of guessing from text; same format in DAQ-1 and DAQ-2 |
| E3 | **One combined server** (FastMCP `mount`) with a switch for the meaning layer and optional tool search | One assistant for now and the past; the on/off switch is the experiment |
| E4 | **Server middleware**: limit long replies, enforce the 2 h window and read-only once, log every call | Fewer per-tool special cases |
| E5 | **Traces** (OpenTelemetry, saved as JSON lines) and **replay fixtures** for E1–E10 | Every run can be inspected and repeated offline |
| E6 | Fix the model slips found: wrong zone label on copied times; the false "control through DAQ-1" in raw replies | Seen in the model comparison |

### Tier B: needs the DAQ-1 tunnel or our own partition (no new approval)

| # | Upgrade | Value | Notes |
|---|---|---|---|
| B1 | **Data-quality results** (DQMF traffic lights in IS) | H | A new question type, "is the data good?". Find which IS server holds them, and whether P-BEAST archives them |
| B2 | **Live error messages** (ERS stream through Webis, time-limited) | M | Live only; no history |
| B3 | **Configuration** (OKS through Webis, running partition) | M | Raw objects only; "disabled" is not "disabled now" |
| B4 | **Histograms** (OH through Webis, as JSON) | L | Numbers serve an LLM better than pictures |

### Tier C: needs supervisor approval

| # | Source | What it adds |
|---|---|---|
| C1 | **Splunk**: ERS archive, CHIP action history, run-efficiency dashboards | Error history; "what did CHIP do?"; Shifter Assistant alerts that are sent as ERS messages |
| C2 | **ELisA e-log search** (REST, read-only token) | "Has this happened before? What did the expert write?"; check e-log summaries against P-BEAST |
| C3 | **Production Webis** on atlasop.cern.ch | Real ATLAS current data |
| C4 | **Run database / RunQuery** | Run list, configuration version, trigger keys |
| C5 | **chATLAS MCP server** | Procedures and documentation from the official ATLAS assistant |
| C6 | Farm health (Icinga) | "Is this host bad?" (E4) |

### Not to do, and why

- **Proactive alerts**: duplicate the Shifter Assistant.
- **Anything that acts** (Run Control, WebRC, Webis POST): out of scope; the other group does
  this.
- **Code-writing agents**: new failure types, harder to audit.
- **Fine-tuning a model**: overfits a small test set and can't be deployed on the gateway.
- **General guardrail frameworks**: they don't check archived values.
- **LLM-based anomaly detection**: worse than simple code.
- **A model as a live verifier**: bigger models were not more accurate, and it adds 10–60 s.
- **Grafana's anonymous proxy to live testbed P-BEAST**: works, but is not meant as an API.

## 3. Our contributions, ranked

1. **Checked against raw data, on real incidents.** A frozen test set (≥ 150 questions)
   with automatic answers from raw P-BEAST, plus replay fixtures. No physics operations
   assistant does this; they use LLM judges or case studies.
2. **The meaning layer, with on/off comparison** (RQ1, RQ3), including "never wrong when
   sure": overclaim rate, and precision and recall of "I don't know".
3. **Failure types of small open models on operations data** (gpt-oss, Qwen, GLM): format
   leaks, invented causes, overclaims, wrong zone labels.
4. **Reusable read-only MCP servers** for IS and P-BEAST that other CERN teams (including the
   group above and chATLAS) can plug in.
5. Single vs multi-agent (RQ2): report inside the paper; little gain expected.

## 4. Showing it

**Demo (15 minutes, replay plus one live call)**
1. The reference question, with the raw curl table beside the answer.
2. **2 June 2025**, "Are we taking data?": layer off says "yes, RUNNING"; layer on says
   "run in progress but zero trigger rate, so not taking data; 12 programs on 11 hosts
   flagged as bad hosts; their process records stale".
3. **15 May 2025**, "Why is the stop stuck?": the timeline, then the error followed down to
   one dead LAr program (exit 11).
4. An unanswerable "why" and a control request: a correct "unknown, because …" and a refusal.
5. Check one e-log-style statement ("run stopped 02:55") against the archive.
6. Scoreboard: accuracy against raw data, overclaims, "I don't know" precision and recall,
   requests per question, zero writes.

**Where to present** (all need ATLAS approval first):
- Next "Knowledge Bases and Agents for CERN" workshop: fastest visibility.
- ACAT 2027 poster (Tokyo, 5–10 Mar 2027): poster abstracts reportedly still open.
- ICALEPCS 2027 (best fit for control rooms; abstracts expected around spring 2027).
- Later: a CHEP paper, and the *Computing and Software for Big Science* journal.

## 5. How this changes the research plan

| Stage (research-plan.md) | Add |
|---|---|
| 0 Housekeeping | Fix the E5 answer key and the E4 description; data freshness note; correct README note on `initialL1CT` rates (they are in ATLAS); never copy Grafana annotations (they contain user logins) |
| 1 Test set and replay | E1–E10 fixtures; questions for timelines, error chains, anomalies, run summaries, freshness |
| 2 Shared foundation | E1–E6 above |
| 3 Meaning layer | A1–A3 as the first concepts ("taking data", "problem present", "stop reason"), plus A9 |
| 3b New (after 3) | A4–A8 and the new DAQ-2 series |
| 4 Setups | Combined server; tool search as setup B |
| 5 Evaluation | gpt-oss-20b and qwen3.8-flash-next-int4; Inspect AI optional |
| 6 More services | Tier B now; Tier C after approval |

## 6. Corrections to earlier work

- **E5 (17 Sep 2025)** is not a clean "error did not affect data taking": the L1 rate fell
  from ≈ 92 kHz to ≈ 30 Hz for 27 s (18:54:34–18:55:01 CEST) just before the NSW error, then
  recovered. Re-check before freezing it as a test answer.
- **E4 (2 June 2025)** is not one bad host: 12 programs on 11 hosts were flagged; their last
  process updates (eleven of them) fall in 00:14:28–00:14:39, just before the rate reached
  zero. The data shows a common failure, not its cause.
- **Trigger rates** are in the ATLAS partition (CTP objects), not in `initialL1CT`.
- **E1** also had a slow STOPRECORDING (6.8 min), besides the 15.7-min STOPARCHIVING.
- **`transitionTime` can be stale**; take step durations from the state-change times.
- **Process records vanish** 1 ms after a program exits; read the last value before that.
- **P-BEAST name lists are cut at 5000** and include all valid objects, so a program on a
  host sorting late (`sbc-*`, `vm-*`) can be missed. Look programs up by an exact pattern.

## 7. Questions for the supervisor (in addition to research-plan §6)

1. Are you connected to the "autonomous Data Taking" work (Avolio, Corso Radu, Marzin,
   Podda)? Can we position our work as its read-only complement?
2. May we present at the next agents workshop or as an ACAT 2027 poster? What ATLAS approval
   is needed?
3. Splunk: a read-only account with REST search for ERS, CHIP actions and run efficiency?
4. ELisA: a read-only token for search?
5. The current Shifter Assistant rule set (the public copy is from 2017)?
6. Which IS server holds the data-quality (DQMF) results, and does P-BEAST archive them?
7. Access to the run database (RunQuery or the Run Number DB), and to the chATLAS MCP server?
8. Is the anonymous testbed Grafana acceptable to read dashboard definitions from?
9. Is the P-BEAST copy we use really updated weekly?

## 8. Sources (main)

- "Towards autonomous Data Taking systems", CERN workshop, 21 Oct 2026:
  indico.cern.ch/event/1716863/contributions/7317485
- Osprey arXiv:2508.15066; ALS assistant arXiv:2509.17255; chATLAS arXiv:2610.37697;
  CMS Archi (CHEP 2026); LHCb Brain (CHEP 2026); semantic channel finding arXiv:2512.18779
- Datadog Bits AI SRE engineering blog; Grafana Investigations (2026); Azure SRE Agent docs
- MCP specification 2026-07-28; FastMCP 4.2.6 (installed); OpenTelemetry GenAI conventions;
  Inspect AI; Arize Phoenix
- Public TDAQ code: DAQAssistant (Shifter Assistant rules), dqmf, elisa_client_api,
  ExpertSystemInterface, RunControl, rn
- Splunk at ATLAS (ACAT 2017, ATL-DAQ-PROC-2017-039); Shifter Assistant (EPJ WoC 214 01028)

Most 2026 papers were read at abstract level; read the full text before quoting numbers.
