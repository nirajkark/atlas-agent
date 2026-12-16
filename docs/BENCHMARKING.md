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

## Results Log (To Be Populated Against Live Services)

> *Note: Live benchmark runs require an active CERN AI Gateway key plus reachable Webis (DAQ-1) and P-BEAST (DAQ-2) instances. Record verified results below after running `benchmarks/run_benchmark.py` across candidate models.*

| Date | Agent | Model | Repeats | Reliability | Robustness | Tool-Seq Consistency | Exact-Text Consistency | Median / p95 Latency | Peak RSS (MB) |
|------|-------|-------|---------|-------------|------------|----------------------|------------------------|----------------------|---------------|
| *TBD* | DAQ-1 | `gpt-oss-20b` | 3 | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* |
| *TBD* | DAQ-1 | *Qwen model* | 3 | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* |
| *TBD* | DAQ-2 | `gpt-oss-20b` | 3 | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* |
| *TBD* | DAQ-2 | *Qwen model* | 3 | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* | *TBD* |
