# ADR-008: Two-Tier Evaluation & Replay Architecture (`evals/`)

- **Status:** Accepted (Target — Implement in Phase 2)
- **Baseline References:** `benchmarks/run_benchmark.py` (157 LOC), `benchmarks/questions_daq1.json` (9 items), `benchmarks/questions_daq2.json` (9 items), `docs/BENCHMARKING.md`, `.gitignore` (L42–57)
- **References:** [WP2 §10 (Evaluation design)](../wp2/WP2-LiteratureReview-AgenticArchitectures.md#L428-L448) · [WP1-RC/PMG §8.4 (Replay harness)](../wp1/WP1-RunControl-ProcessManagement.md#L895-L904)

## Context

On branch `testing` (`a47a8fd`), `benchmarks/run_benchmark.py` has four verified limitations:
1. **No automated answer correctness check:** `docs/BENCHMARKING.md` (L69) notes `run_benchmark.py` checks completion and `expect_tools` only; answer correctness required a separate ad-hoc script.
2. **Zero PR CI signal:** Every run requires CERN VPN / Webis SSH and live CERN AI Gateway inference, so pull requests get no automated eval feedback on guardrails, grounding, or tool contracts.
3. **No multi-turn or corrupted-answer coverage:** Both JSON files have 9 single-turn questions with `history=None` hardcoded (`run_benchmark.py` L68); follow-up freshness, clarification carry-over, typos, and Grounding v2 recall are never benchmarked.
4. **Incomplete reporting & RSS:** Writes JSON only (`run_benchmark.py` L152; Markdown summary output not yet implemented) and measures only agent-process RSS (excluding the MCP server child process).

Additionally, `.gitignore` (L42–57) prohibits committing raw CERN recordings containing internal hostnames or application names.

## Decision

Replace `benchmarks/` with a versioned, **two-tier `evals/` harness**:

```text
evals/
├── datasets/v1/{common,is_live,is_archive}/   # Versioned YAML suites (single_turn, multi_turn, guardrails, grounding)
├── fixtures/{is_live,is_archive}/             # Strictly synthetic/redacted Webis & P-BEAST JSONs (safe to commit)
├── runners/offline.py                         # Tier 1: PR CI (<10s, 0 network, 0 LLM)
├── runners/live.py                            # Tier 2: CERN VPN/SSH (multi-model -> JSON + Markdown)
└── results/                                   # Gitignored raw runs
```

1. **Tier 1 — Offline PR Eval (`evals/runners/offline.py`, blocking in GitHub Actions):**
   - Runs in `<10 s` with zero network/LLM cost on every path-scoped PR.
   - Evaluates: (a) `guardrails.yaml` (table pastes, missing-timezone guard, live-freshness phrases, typo guard, and negative controls such as *"Start time of the last run?"*); (b) `grounding.yaml` (synthetic corrupted answers verifying recall on bad numbers, scaled IDs, leaked `detail` values, and flipped FSM states); (c) mock-MCP tool contract flows over synthetic `fixtures/`; and (d) `tdaq-contracts` WP2 vocabulary collision test.
2. **Tier 2 — Live Multi-Model Benchmark (`evals/runners/live.py`, CERN VPN + Webis SSH):**
   - Runs `single_turn.yaml` and `multi_turn.yaml` across `gpt-oss-20b` and `qwen3.8-27b-fp16` (`3` repeats, `temperature=0`, `seed=0`).
   - Enforces **live vs. archive oracle separation:** `is_archive` asserts exact immutable archived facts; `is_live` uses dynamic oracle assertions verifying the answer matches the live Webis/tool payload from that run, called expected tools, and had zero `[Check:]` flags.
   - Reports established WP2 metrics: automated correctness, `pass^k` tool-sequence consistency (τ-bench [15]), `Coverage@Acc` abstention over structured `not_answered`/refusals (Wen et al. [16]), multi-turn live-freshness compliance, median/p95 latency, and **combined agent + MCP server RSS**, writing both timestamped `.json` and `.md` reports plus optional `--baseline` diffs.

## Alternatives Considered

- **Keep live-only `benchmarks/`:** Leaves PRs blind to grounding, guardrail, and contract regressions whenever contributors are off CERN VPN or iterating quickly.
- **Commit raw CERN recordings as fixtures:** Violates CERN internal hostname/application-name confidentiality rules already enforced in `.gitignore`.

## Consequences

- **Positive:** Fast, deterministic PR regression protection for every service team; reproducible Deliverable 2 benchmarking across models and multi-turn scenarios; scales cleanly to `pmg`, `config_oks`, and `ers` by adding `datasets/v1/<svc>/` and `fixtures/<svc>/`.
- **Tradeoff:** Requires maintaining synthetic fixtures that track real Webis/P-BEAST JSON schemas (mitigated by sharing `tdaq-contracts` schema validation across fixtures and live tools per WP2 Principle 6).
