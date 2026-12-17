# Benchmarks (Deliverable 2)

Reproducibility, robustness, latency, and resource-usage benchmarks for the separate DAQ-1 (IS/Webis) and DAQ-2 (P-BEAST) agents.

## Run

```bash
# DAQ-1 (requires reachable Webis and AIGW_API_KEY)
uv run --directory daq1 python ../benchmarks/run_benchmark.py \
  --agent daq1 --model gpt-oss-20b --repeats 3 --webis http://127.0.0.1:8080

# DAQ-2 (requires reachable P-BEAST and AIGW_API_KEY)
uv run --directory daq2 python ../benchmarks/run_benchmark.py \
  --agent daq2 --model gpt-oss-20b --repeats 3
```

Each question may give `expected` (the answer a person checked against IS or P-BEAST) and
`expect_contains` (facts the reply must hold, case-insensitive; an inner list means any one of
them). A run is `correct` when the reply holds every fact; questions without `expect_contains` are
graded by hand from `expected`. At the end the runner prints one line per question: correct runs,
identical text, identical tool calls, tool use as expected, median seconds. Peak memory is not
measured on Windows. After correcting `expect_contains`, re-grade a saved report without calling
the model again: `--agent daq2 --rescore benchmarks/results/<file>.json`.

See [docs/BENCHMARKING.md](../docs/BENCHMARKING.md) for metric definitions and the results log.
