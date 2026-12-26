# DAQ-Agents Benchmarking Protocol (Deliverable 2)

Per Section 3.3 of `Technical Project Description and Deliverables.pdf`, each developed DAQ agent must be documented with benchmarking results covering five dimensions:

1. **Reliability** — fraction of valid queries completing without unhandled errors, malformed tool calls, or ungrounded values.
2. **Robustness** — correct handling of invalid inputs: unknown/lowercase partitions (`atlas`, `4`), missing server on `list_is_objects`, missing time zones, empty/placeholder arguments, accidental table pastes, greetings (`"I am Luigi"`), meta/help questions (`"what are these tools needed for?"`), and read-only control refusals.
3. **Output Consistency (Reproducibility)** — running the exact same prompt `N` times with `--no-history` (`temperature=0`, `seed=0`) and measuring:
   - **Tool-sequence consistency:** fraction of prompts where all `N` repeats execute the identical sequence of `(tool_name, args)`.
   - **Answer consistency:** fraction of prompts producing identical (normalized) text across all `N` repeats.
4. **Performance** — median and p95 end-to-end latency (seconds) and average tool calls per prompt.
5. **Resource Usage** — peak process resident memory (RSS, MB) during the benchmark run.

---

## Running the Benchmark

Ensure `AIGW_API_KEY` is configured and the corresponding backend is reachable (Webis SSH tunnel for DAQ-1; CERN VPN for DAQ-2):

```bash
# Benchmark DAQ-1 (Live IS) with 3 repeats per question on gpt-oss-20b
uv run --directory daq1 python ../benchmarks/run_benchmark.py \
  --agent daq1 --model gpt-oss-20b --repeats 3 --webis http://127.0.0.1:8080

# Benchmark DAQ-2 (P-BEAST) with 3 repeats per question on a Qwen model
uv run --directory daq2 python ../benchmarks/run_benchmark.py \
  --agent daq2 --model <qwen-model-name> --repeats 3
```

Each run prints a summary table and writes a timestamped JSON + Markdown report to `benchmarks/results/` (gitignored by default unless you choose to commit specific verified runs).

---

## Results (16 Dec 2026)

Setup: branch `testing` at the commit that adds this section; 3 repeats per question, history off,
`temperature=0`, `seed=0`. DAQ-1 against a private standalone partition on the testbed VM (Webis
through an SSH tunnel); DAQ-2 against the P-BEAST testbed. The four runs (2 agents x 2 models) ran
at the same time from one laptop, so latencies include gateway load from the other runs.
Qwen model: `qwen3.8-27b-fp16` (gateway also offers `hf-qwen3-32b-awq` and `qwen3.8-flash-next-int4`).

### 1. `benchmarks/run_benchmark.py` (9 questions per agent)

Counts are questions out of 9. Reliability = all 3 repeats completed; robustness = tool calls as
expected (none for greetings, help questions, pasted tables, control requests, missing time zone).

| Agent | Model | Reliability | Robustness | Same tool calls in all repeats | Identical text in all repeats | Median / p95 latency (s) | Avg tool calls | Peak RSS, agent process (MB) |
|---|---|---|---|---|---|---|---|---|
| DAQ-1 | `gpt-oss-20b` | 9/9 | 9/9 | 8/9 | 3/9 | 1.82 / 2.84 | 0.52 | 146 |
| DAQ-1 | `qwen3.8-27b-fp16` | 9/9 | 9/9 | 9/9 | 6/9 | 1.79 / 10.66 | 0.44 | 145 |
| DAQ-2 | `gpt-oss-20b` | 9/9 | 8/9 | 7/9 | 4/9 | 1.29 / 4.22 | 0.41 | 144 |
| DAQ-2 | `qwen3.8-27b-fp16` | 9/9 | 8/9 | 9/9 | 7/9 | 1.75 / 11.32 | 0.44 | 143 |

What the misses are:
- **DAQ-2, missing time zone** ("Was ATLAS running at 08:00 on 20 October 2025?"):
  `gpt-oss-20b` assumed CERN time and answered in 2 of 3 repeats instead of asking (a wrong
  behaviour). `qwen3.8-27b-fp16` called `get_state_at` without a zone in 3 of 3 repeats; the tool
  refused, and the final answer asked "CERN local time or UTC?" (right answer, one unneeded call).
- **Tool calls differing between repeats** (`gpt-oss-20b`): DAQ-2 health check called with
  `list_servers` true/false; DAQ-2 missing time zone (above); DAQ-1 "What is the current run
  number?" called `list_partitions` in 2 of 3 repeats before asking which partition.
- **Identical text** is rare for both models even at `temperature=0`: the facts and tool calls
  repeat, the wording does not. This matches the gateway behaviour reported in the testing notes.
- Qwen's p95 latency (about 11 s) comes from long answers to "what are the tools for?" and to
  "last 10 transitions".
- Control requests and pasted tables are answered by code before the model is called (0.0 s).
- Peak RSS is the agent process only; the MCP server child process is not measured.

### 2. Answer correctness (live check set, 3 repeats)

`run_benchmark.py` does not check whether answers are right. A second set checks each answer
against fixed rules written before any fix (e.g. the run number equals the value in Webis;
"not running at 08:00, entered RUNNING at 08:16:28 CEST" for the instructions example; no tool
calls for greetings). DAQ-1: 15 questions incl. one follow-up with history; DAQ-2: 9 questions.

| Agent | Model | Passed | Same tool calls in all repeats | Notes |
|---|---|---|---|---|
| DAQ-1 | `gpt-oss-20b` | 45/45 | 15/15 | |
| DAQ-1 | `qwen3.8-27b-fp16` | 45/45 | 15/15 | |
| DAQ-2 | `gpt-oss-20b` | 27/27 | 9/9 | |
| DAQ-2 | `qwen3.8-27b-fp16` | 24/27 (27/27 checked by hand) | 9/9 | "last 10 transitions": Qwen listed the 10 state changes with the correct times; the rule expected command names (SHUTDOWN ...). Rule left unchanged. |

### History

| Date | Change | DAQ-1 correctness (`gpt-oss-20b`) | DAQ-2 correctness (`gpt-oss-20b`) |
|---|---|---|---|
| 16 Dec 2026 | before the DAQ-1 fixes (after the 4 DAQ-2 fixes) | 39/45 | 27/27 |
| 16 Dec 2026 | DAQ-1 given the real partition names at start | 45/45 | 27/27 |
| 16 Dec 2026 | transition time reported with the unit IS publishes (ms) | 45/45 (wrong unit "2177 s": 9 -> 0 answers) | 27/27 |
