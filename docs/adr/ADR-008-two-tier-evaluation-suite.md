# ADR-008: Two-Tier Evaluation Suite

- **Status:** Accepted
- **Scope:** `evals/` (`tdaq-evals`), `.github/workflows/ci-*.yml`, `docs/BENCHMARKING.md`

## Context

Evaluating TDAQ agents solely via live LLM calls against CERN Point-1/testbed backends is slow, requires CERN VPN and `AIGW_API_KEY`, and cannot serve as a deterministic PR gate. Conversely, unit tests alone do not measure real multi-model reliability (`pass^k`), calibrated abstention (`Coverage@Acc`), tool-sequence reproducibility, latency, or combined memory footprint.

## Decision

Split evaluation into a packaged workspace member (`evals/` → `tdaq-evals`) providing two complementary tiers:

1. **Tier 1 — Offline PR Gate (`tdaq-eval-offline` / `tdaq_evals.offline`):**
   - Budget: `0` LLM calls, `0` network calls, `< 10 s`.
   - Enforced by `import-linter` to import **zero** LLM SDKs, `fastmcp`, `tdaq_agent`, `tdaq_cli`, or `readline`.
   - Validates versioned YAML datasets (`evals/datasets/v1/common/{guardrails,grounding}.yaml`, `evals/datasets/v1/{is_live,is_archive}/{single,multi}_turn.yaml`), WP2 vocabulary collisions, synthetic `ProvenanceEnvelope` v1.0 fixtures (`evals/fixtures/`), and synthetic-only confidentiality (rejecting real CERN internal hostnames).
   - Runs automatically on every GitHub Actions PR workflow.
2. **Tier 2 — Live Multi-Model Benchmark (`tdaq-eval-live` / `tdaq_evals.live`):**
   - Modularized into `metrics.py` (`pass^k`, `Coverage@Acc`, latency p50/p95, combined agent + MCP server RSS via `/proc`), `scoring.py` (expected tools/phrases, forbidden `[Check:]`/`[Unverified]` markers, dynamic live-IS oracle, abstention detection), `report.py` (timestamped JSON + Markdown reports in gitignored `evals/results/`), and `live.py`.
   - Runs configurable `repeats` (default 3) with `temperature=0` and `seed=0` against real MCP servers and CERN AI Gateway models.

## Consequences

- Every PR gets deterministic guardrail, grounding, schema, contract, and fixture verification in under 10 seconds with zero credentials or network access.
- Live multi-model comparisons stay reproducible, comparable across refactors, and aligned with WP2 §10 benchmarking metrics.
