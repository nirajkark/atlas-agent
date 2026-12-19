# Architectural Decision Records (ADRs)

This directory records the core architectural decisions for evolving `atlas-agent` from the two standalone CLI prototypes on branch `testing` (`a47a8fd`) to a production-grade, 5-service ATLAS TDAQ read-only MCP platform.

> **Status note:** All ADRs below are **Accepted (Target Architecture — Pending Phase 1–2 Implementation)**. Current code on `testing` (`a47a8fd`) is documented in [docs/ARCHITECTURE.md](../ARCHITECTURE.md); the full target design and phased roadmap live in [docs/PRODUCTION_ARCHITECTURE.md](../PRODUCTION_ARCHITECTURE.md).

| ADR | Title | Status | Implementation Phase |
|---|---|---|---|
| [ADR-001](ADR-001-semantic-service-naming.md) | Semantic Service Naming (`is_live`, `is_archive` + Future Services) | Accepted (Target) | Phase 2 |
| [ADR-002](ADR-002-strict-unknown-partitions.md) | Strict `available=False` for Absent/Unknown Live Partitions | Accepted (Target) | Phase 1 |
| [ADR-003](ADR-003-contracts-runtime-split.md) | Two-Package Shared Core (`tdaq-contracts` + `tdaq-runtime`) in One `uv` Workspace | Accepted (Target) | Phase 1–2 |
| [ADR-004](ADR-004-vocabulary-registry-and-collision-test.md) | WP2 Semantic Vocabulary Registry & CI Collision Test | Accepted (Target) | Phase 1 |
| [ADR-005](ADR-005-four-value-effect-taxonomy.md) | Four-Value Tool Effect Taxonomy (`read`, `read-heavy`, `subscribe`, `mutate`) | Accepted (Target) | Phase 1 |
| [ADR-006](ADR-006-structural-guardrails-no-intent-regex.md) | Structural Guardrails & Grounding v2 Without Pre-LLM Intent Regex Filters | Accepted (Target) | Phase 1 |
| [ADR-007](ADR-007-stateless-mcp-and-deferred-orchestration.md) | Stateless Independent MCP Servers, Dual Transport Seam & Deferred Phase 3 Extensions | Accepted (Target) | Phase 2 (seam) / Phase 3 (deferred) |
| [ADR-008](ADR-008-two-tier-evaluation-architecture.md) | Two-Tier Evaluation & Replay Architecture (`evals/`) | Accepted (Target) | Phase 2 |
