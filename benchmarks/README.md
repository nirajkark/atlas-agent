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

See [docs/BENCHMARKING.md](../docs/BENCHMARKING.md) for metric definitions and the results log.
