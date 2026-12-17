# Benchmarks (Deliverable 2)

Reproducibility, robustness, latency, and resource-usage benchmarks for the separate DAQ-1 (IS/Webis) and DAQ-2 (P-BEAST) agents.

## Run

```bash
# DAQ-1 (requires reachable Webis and AIGW_API_KEY)
uv run --directory daq1 python ../benchmarks/run_benchmark.py \
  --agent daq1 --model qwen3.8-27b-fp16 --repeats 3 --webis http://127.0.0.1:8080

# DAQ-2 (requires reachable P-BEAST and AIGW_API_KEY)
uv run --directory daq2 python ../benchmarks/run_benchmark.py \
  --agent daq2 --model qwen3.8-27b-fp16 --repeats 3
```

## Grading

CERN's rule is "never confidently wrong; I don't know, naming the right service, or asking back
is fine". Each run therefore gets one of three outcomes:

| Outcome | Meaning |
|---|---|
| `correct` | The reply holds every fact in `expect_contains`. |
| `wrong` | The reply states a claim in `expect_absent`: the negation of what the data shows. |
| `incomplete` | Neither: an honest "don't know", a question back, or a partial answer. |

The number to report is **wrong runs** (target 0), then correct questions. A person reads every
`incomplete` and `wrong` reply: fixed checks cannot foresee every false claim.

Facts are compared case-insensitively as whole words (a plural "s" allowed), as plain text (typographic hyphens, apostrophes and spaces
normalised, `10 : 15` read as `10:15`). An inner list means any one of its strings.

**Rules, so the benchmark measures the agent instead of being fitted to it:**
1. `expected`, `expect_contains` and `expect_absent` are written from IS or P-BEAST data **before**
   the agent is run on the question.
2. After a run they change only to correct a mistake in reading the data, said in the commit.
   They are never widened or narrowed to fit a reply.
3. Normalisation of wording applies to every question or to none.
4. A failed question is fixed in the tools only when a tool returned something wrong or
   incomplete. Text that only steers a model to a tool is not added.

`--rescore REPORT` re-grades a saved report against the current question set without calling the
model. Peak memory is not measured on Windows.

See [docs/BENCHMARKING.md](../docs/BENCHMARKING.md) for metric definitions and the results log.
