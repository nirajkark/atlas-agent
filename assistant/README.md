# Assistant: one entry point for current and past data (Stage 4)

DAQ-1 answers about **now** (IS through Webis); DAQ-2 about **the past** (P-BEAST). This folder
puts both behind one assistant, so a shifter does not have to know which one to ask.

```
question -> agent.py -MCP/stdio-> server.py (44 tools)
                                              ├─ now_*  = DAQ-1 server (14 tools) -> Webis -> IS
                                              └─ past_* = DAQ-2 server (30 tools) -> P-BEAST
```

## Step 1: one combined server (done)

| File | Purpose |
|---|---|
| `backends.py` | Loads `daq1/server.py` and `daq2/server.py` side by side under their own module names (both files are called `server.py`) |
| `server.py` | One FastMCP server: DAQ-1 mounted as `now_*`, DAQ-2 as `past_*`; the tools are unchanged |
| `transport.py` | Starts the combined server as a child process and forwards only the settings both halves need (`WEBIS_URL`, `WEBIS_TZ`, `WEBIS_REPLAY`, `PBEAST_URL`, `PBEAST_CA_BUNDLE`, `PBEAST_REPLAY`, `TDAQ_MEANING`), never the LLM key |

Checked by the tests:
- 44 tools: 14 `now_` and 30 `past_`; tools with the same name (`list_partitions`, `explain_tdaq_term`) are kept
  apart by the prefix.
- Every tool stays read-only after mounting.
- `now_` calls reach IS, `past_` calls the archive; an unreachable Webis is `available: false`.
- `TDAQ_MEANING=off` removes DAQ-2's 9 rule tools (35 tools left).
- The reference question (ATLAS at 08:00 CERN time on 20 Oct 2025: NONE, RUNNING from
  08:16:28 CEST) end to end through the child process, on the replay (skipped without the
  untracked fixtures).

```bash
cd assistant
uv sync
uv run pytest -q
uv run python server.py          # MCP over stdio
```

## Step 2: now vs past (done)

| File | Purpose |
|---|---|
| `prompt.py` | One prompt: routing rules, then DAQ-1's rules as `now_*` and DAQ-2's as `past_*` (reused, not copied; the two lines that send the user to the other assistant are dropped) |
| `routing.py` | Which half a tool reaches; whether a question asks about now, the past or both; the notes below |
| `agent.py` | The shared answer loop (`tdaq_common.checks`) plus the notes; command line |
| `bench/` | 30 questions labelled now / past / both, scorer (right / extra / wrong) and runner |

Routing rules (prompt): present -> `now_*`; a past time -> `past_*`; now compared with a past
time -> both, each value labelled current or archived; never call an archived value current.

The prompt asks; code checks. After every answer, `routing.notes` compares what the question
asks with the halves the tool calls reached and adds a `[Check: ...]` line when they disagree:

| Question | Tools read | Note |
|---|---|---|
| about now | only `past_*` (or the reply calls archived data "currently ...") | archived data, not the current state |
| about the past | only `now_*` | IS has no history |
| now compared with the past | one half | the comparison is incomplete |

A reply that already says its data is not live gets no note.

```bash
uv run python agent.py -v -q "Is ATLAS running now, and was it at 08:00 CERN time on 20 October 2025?"
PBEAST_REPLAY=../daq2/bench/fixtures uv run python -m bench.run_routing   # needs the AI gateway
```

### Results (13 December 2026)

**Routing run** (gpt-oss-20b, 30 questions, archive on the recordings, Webis not reachable):

| | now (10) | past (10) | both (10) | all (30) |
|---|---|---|---|---|
| ours: right / extra / wrong | 1 / 9 / 0 | 10 / 0 / 0 | 8 / 0 / 2 | 19 / 9 / 2 |
| DeepEval tool correctness (mean) | 0.40 | 1.00 | 1.00 | 0.80 |
| Pydantic Evals check, strict | 0.1 | 1.0 | 0.8 | 0.63 |
| Pydantic Evals check, extra calls allowed | 1.0 | 1.0 | 0.8 | 0.93 |

- The 9 "extra" calls are questions about now that also read the archive: Webis was not
  reachable, so IS answered `available: false`, and the prompt allows the newest archived
  value when it is labelled as archived. To repeat with Webis up (step 3).
- The 2 "wrong" (B03, B05) each read one half; both got the "comparison is incomplete" note,
  so the code check caught what the prompt missed.
- DeepEval's formula divides by the calls made, so it does not see a missing half: B03 and
  B05 score 1.0 there. Our count and Pydantic's check do see it.

**Reading the question: our word rules vs semantic-router** (`bench/semantic.py`; 12 example
questions per route, local FastEmbed encoder, not tuned):

| | 30 routing questions | DAQ-2 bench (320, written earlier) |
|---|---|---|
| word rules (`routing.expected`) | 30/30 | 320/320 |
| semantic-router | 18/30 (now 6, past 8, both 4) | 318/320 |

semantic-router matches by topic (rate, beam mode, fault), but here the route depends on time
words ("now", "at 08:30 on 20 October"); "both" questions, which mix the two, were its weakest.
Caveat: the 30 questions and the word rules were written by the same person; the DAQ-2 bench
was not written for this, and both methods do well there.

```bash
uv sync --extra router && uv run python -m bench.semantic      # comparison (no network after the model download)
uv run python -m bench.score bench/results/raw/routing-*.jsonl   # rescore a saved run
```

## Step 4: Setups A, B, and C + Paired Comparison Runner (done)

All three Stage 4 architectures (`research-plan.md` RQ2) share the exact same combined MCP server,
read-only tools, model, safety/grounding checks, and global 12-tool-call step budget (`setups.py`):

| Setup | Flag | How it works |
|---|---|---|
| **A (`single`)** | `--setup single` (or `A`) | One LangGraph agent with all 40 tools (`12 now_*` + `28 past_*`) |
| **B (`router`)** | `--setup router` (or `B`) | Deterministic pre-router (`routing.expected`) binds only the relevant half (`12 now_*`, `28 past_*`, or `40` for comparisons) with a scoped prompt |
| **C (`multi`)** | `--setup multi` (or `C`) | Coordinator agent delegating via `ask_live_is` and `ask_archived_pbeast` to isolated single-half specialists sharing one global step budget and grounding payload |

```bash
uv run python agent.py --setup router -v -q "Is ATLAS running right now?"
uv run python agent.py --setup multi  -v -q "Is ATLAS running now, and was it at 08:00 CERN time on 20 October 2025?"

# Paired comparison across A, B, and C on the same questions and replay fixtures:
PBEAST_REPLAY=../daq2/bench/fixtures uv run python -m bench.compare --setups single,router,multi --repeats 1
uv run python -m bench.compare --rescore bench/results/raw/compare-*.jsonl
```

## Unified Local Web UI (`ui.py`)

A localhost-only (`127.0.0.1`) browser UI covering both **Live IS** (`now_*`) and **Archived P-BEAST** (`past_*`) in one page:
- Dual live health indicators (`Live IS` partition count + `P-BEAST` archive/replay/simulator mode).
- Live switcher between **Setup A (`single`)**, **Setup B (`router`)**, and **Setup C (`multi`)**.
- Color-coded **`LIVE · IS`** and **`ARCHIVED · P-BEAST`** badges on every tool call disclosure, plus structured guardrail banners (`[Check: ...]`).
- Strict CSP (no inline scripts/styles), CSRF `Sec-Fetch-Site`/`Origin` checks, 32 KB body cap, `ContextVar` request isolation, and bounded 6-turn sessions.

```bash
uv run python ui.py                          # http://127.0.0.1:8765 (default setup=single)
uv run python ui.py --setup router --port 8765
```

## Supervisor Demo Console (`demo_ui.py`)

A dedicated localhost presentation UI for live supervisor demos (eduVPN + Webis SSH tunnel, or
offline replay fixtures), kept separate from `ui.py`:
- **True Meaning Layer ON (44 tools) vs OFF (35 tools)** backed by separate `TDAQ_MEANING=on` and
  `TDAQ_MEANING=off` MCP server processes — supports both individual toggling and 1-click parallel
  **Side-by-Side ON vs OFF Comparison** (`POST /api/compare`).
- **Curated 6-chapter Demo Script sidebar** (`demo_catalog.py`): CERN reference baseline, Meaning
  ON vs OFF A/B proofs (E4 taking-data, E5 fault, REF stale beam flag, E5 25s rate dip, E1
  timeline), safety & guardrail conditions (read-only refusal, missing timezone, DST gap, seasonal
  zone mismatch, >2 h window cap, causal "why" guard, archive lag, anti-overclaim), live IS,
  unified Now vs Past routing, and ROS/summary/glossary tools.
- **Scoreboard & Recorded Failure Gallery tab** displaying verified ON vs OFF benchmark bars,
  safety KPIs, and real Before/After incident cards.

```bash
uv run python demo_ui.py                     # http://127.0.0.1:8765 (fixed model gpt-oss-20b)
uv run python demo_ui.py --setup router --port 8766
```

## Stage 5 Evaluation & Cross-Service Benchmark (`bench/stats.py`, `bench/both_questions.json`)

- `bench/both_questions.json` + `bench/both_questions.py`: 12 paired live-vs-past comparison questions with programmatic answer checks.
- `bench/stats.py`: Pure-Python exact two-sided McNemar test, Holm–Bonferroni correction, 10,000-resample 95% bootstrap confidence intervals, and RQ3 abstention precision/recall/F1 + overclaim rate.

```bash
uv run python -m bench.stats bench/results/raw/compare-*.jsonl --baseline single
```
