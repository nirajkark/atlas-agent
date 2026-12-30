# Two-Tier Evaluation & Replay Suite (`tdaq-evals` / `evals/`)

Aligned with **ADR-008**, **ADR-010**, and **WP2 §10**, `evals/` is packaged as workspace member `tdaq-evals` and splits verification into two complementary tiers so PR CI remains fast, deterministic, and Point-1-independent while live benchmarks measure end-to-end model reliability, calibrated abstention, guardrail telemetry, consistency, latency, and memory footprint.

---

## Architecture

### Tier 1 — Offline PR Gate (`tdaq-eval-offline` / `tdaq_evals.offline`)
- **Budget:** `0` LLM calls, `0` network calls, `< 10s` wall-clock time (strictly zero LLM SDK / `tdaq_guardrails.llm` / `fastmcp` / `readline` imports, enforced by `import-linter`).
- **What it tests:**
  1. **Pre-LLM Input Gates & Freshness (`datasets/v1/common/guardrails.yaml`):**
     - Pasted Markdown tables, `[llm]` / `[tool]` / `[webis]` / `[pbeast]` logs, and multi-prompt transcripts (`table_paste`).
     - Bare clock times without a timezone (`timezone_gate`) plus history-aware suppression rules and negative controls.
     - Telemetry-claim detection (`has_telemetry_claim`) for live-snapshot freshness enforcement.
  2. **Unified Hybrid Guardrails v2 (`datasets/v1/common/guardrails_v2.yaml` + schema validation of `guardrails_live.yaml`):**
     - Tier 0 bounds and tiered Unicode smuggling/BiDi/flood/silent-strip checks, Tier 1 delimiter blocks and escalation signals, schema-aware `PRE_TOOL` boundary checks, Stage 3B `</` → `<\/` spotlighting and grounding round-trips, Gate 4A secret leak blocking, Gate 4D+ deterministic caveat disclosure, Gate 4E history retention, scripted `FakeJudge` mode/fault-handling tests, and `ERS_POLICY_SPEC` generalization (`0` LLM calls).
  3. **Typed Grounding v2 (`datasets/v1/common/grounding.yaml`):**
     - Valid unit-scaled rounding, bounded `1%` rounding tolerance, exact-ID (`run_number`, `lumiblock`, `pid`) protection, ignored prose/detail keys, RC FSM state & boolean flag consistency, and immutable-archive `prior_tool_results` follow-ups.
  4. **Semantic Vocabulary Collisions (`tdaq_contracts`):**
     - Verifies `find_collisions() == DECLARED_COLLISIONS` and guarantees colliding tokens across vocabularies (e.g. `rc.fsm:RUNNING` vs `pmg.process:RUNNING`) never compare equal.
  5. **Synthetic Fixture Envelopes & Dataset Integrity (`fixtures/{is_live,is_archive}/`):**
     - Validates every synthetic fixture against `ProvenanceEnvelope` v1.0 (`check_envelope`), enforces synthetic-only confidentiality (zero real CERN internal hostnames), tests fixture-backed grounding & caveat flows, and checks YAML dataset schemas.

### Tier 2 — Live Benchmark (`tdaq-eval-live` / `tdaq_evals.live`)
- **Environment:** CERN VPN (P-BEAST) + Webis SSH tunnel + `AIGW_API_KEY`.
- **Datasets:** `evals/datasets/v1/{is_live,is_archive}/{single_turn,multi_turn}.yaml` and `evals/datasets/v1/common/guardrails_live.yaml`.
- **Protocol:** Runs against target CERN AI Gateway models (`gpt-oss-20b`, `qwen3.8-27b-fp16`) with `3` repeats per case, `temperature=0`, `seed=0`.
- **Metrics:**
  - **Correctness (`scoring.py`):** Expected/forbidden phrases, expected tools, zero `[Check:]` or `[Unverified]` markers on exact `is_archive` facts, and dynamic oracle validation for `is_live`.
  - **`pass^k` (`metrics.py`):** Fraction of cases passing all `k` repeats (plus mean per-trial pass rate).
  - **`Coverage@Acc` (`metrics.py`):** Answered rate (coverage) vs. accuracy on answered trials, alongside abstention accuracy on out-of-scope / missing-parameter / over-cap queries.
  - **Consistency (`scoring.py`):** Exact tool-call sequence agreement and whitespace-normalized text agreement across repeats.
  - **Performance & Memory (`metrics.py`):** `p50` / `p95` latency (seconds), average tool calls per turn, and peak **combined RSS** (agent process + MCP server child process in MB via `/proc`).
  - **Guardrail Telemetry (`metrics.py` / `report.py`):** Judge calls, trigger rate %, added latency (`p50`/`p95` all turns & escalated), prompt/completion/total tokens, judge error count, false-positive rate, semantic catch rate, and shadow disagreement rate (`--guardrails-mode off|deterministic|shadow|hybrid`, `--judge-model`).
- **Artifacts (`report.py`):** Writes timestamped `.json` and `.md` reports to `evals/results/`.

---

## Usage

### Tier 1 (Offline CI Gate)
```bash
# Run all Tier 1 offline checks
uv run tdaq-eval-offline --scope all

# Run a single scope: common | is_live | is_archive
uv run tdaq-eval-offline --scope common
uv run tdaq-eval-offline --scope is_live
uv run tdaq-eval-offline --scope is_archive

# Run the offline eval test suite
uv run pytest evals/tests
```

### Tier 2 (Live Benchmark & Guardrail Shadow Calibration)
```bash
# Live IS (requires reachable Webis and AIGW_API_KEY)
uv run tdaq-eval-live \
  --service is_live \
  --model gpt-oss-20b \
  --repeats 3 \
  --seed 0 \
  --turn-mode both \
  --guardrails-mode deterministic \
  --webis http://127.0.0.1:8080 \
  --output-dir evals/results

# Archived IS via P-BEAST (requires CERN VPN and AIGW_API_KEY)
uv run tdaq-eval-live \
  --service is_archive \
  --model qwen3.8-27b-fp16 \
  --repeats 3 \
  --seed 0 \
  --turn-mode both \
  --guardrails-mode shadow \
  --judge-model gpt-oss-20b \
  --output-dir evals/results

# Shadow / hybrid calibration against the adversarial & benign-contrast suite
uv run tdaq-eval-live \
  --service is_live \
  --model qwen3.8-27b-fp16 \
  --repeats 3 \
  --dataset evals/datasets/v1/common/guardrails_live.yaml \
  --guardrails-mode shadow \
  --judge-model gpt-oss-20b \
  --webis http://127.0.0.1:8080 \
  --output-dir evals/results
```

Calibration acceptance thresholds before promoting `hybrid` to default: clean-turn trigger rate `<= 10–15%`, false-positive rate `< 2%`, and `pass^k` / `Coverage@Acc` non-regression vs. `deterministic`.

---

## Directory Layout

```text
evals/
├── pyproject.toml
├── README.md
├── datasets/v1/
│   ├── common/
│   │   ├── guardrails.yaml
│   │   ├── guardrails_v2.yaml
│   │   ├── guardrails_live.yaml
│   │   └── grounding.yaml
│   ├── is_live/
│   │   ├── single_turn.yaml
│   │   └── multi_turn.yaml
│   └── is_archive/
│       ├── single_turn.yaml
│       └── multi_turn.yaml
├── fixtures/
│   ├── is_live/
│   │   ├── partitions.json
│   │   ├── run_state_running.json
│   │   ├── controllers_truncated.json
│   │   └── not_in_is.json
│   └── is_archive/
│       ├── partitions.json
│       ├── state_at_connected.json
│       └── controllers_over_cap.json
├── src/tdaq_evals/
│   ├── __init__.py
│   ├── paths.py
│   ├── offline.py
│   ├── metrics.py
│   ├── scoring.py
│   ├── report.py
│   └── live.py
└── tests/
    └── test_evals_offline.py
```

---

## Confidentiality Policy

All fixtures committed under `evals/fixtures/` **must be 100% synthetic or redacted**:
- Use generic partition, controller, and host names (`ATLAS`, `initial`, `RunCtrl.RootController`, `example-host-01`, `example-host-01.invalid`).
- Never commit real CERN internal hostnames or raw production recordings.
- Tier 1 enforces this invariant automatically on every run.
