# ADR-007: Stateless Independent MCP Servers, Dual Transport Seam & Deferred Phase 3 Extensions

- **Status:** Accepted (Target — Dual Transport Seam in Phase 2; Orchestrator / UI Deferred to Phase 3)
- **References:** [PRODUCTION_ARCHITECTURE.md §2, §6, §8](../PRODUCTION_ARCHITECTURE.md) · [WP2 §8–9](../wp2/WP2-LiteratureReview-AgenticArchitectures.md#L277-L426)

## Context

The platform currently serves two active teams (`is_live` and `is_archive`) via standalone CLI agents. While the long-term vision covers all five ATLAS TDAQ services, possible cross-service reasoning (e.g., `rc.fsm` vs. `pmg.process` disagreement detection), and an optional shared shifter Web UI, building a full multi-service orchestrator, Redis session store, CERN OIDC FastAPI gateway, React frontend, and a stateful `PendingClarification` classifier today would introduce massive premature complexity and maintenance burden before a third service or approved Web UI deployment exists.

At the same time, choices made in Phases 1–2 must not block scaling to 5 services or a Web UI later.

## Decision

1. **Keep every MCP server 100% stateless and independently deployable:**
   - Conversation history and session state live strictly in the host/client layer (`tdaq_runtime/agent/cli.py` now; a future gateway `SessionStore` in Phase 3), never inside MCP servers.
2. **Build three low-cost production seams in Phase 2:**
   - **Dual MCP transport:** Every server defaults to `stdio` (`PythonStdioTransport` for CLI and offline CI) and supports `--transport http` (FastMCP native Streamable HTTP) for shared staging and future gateway integration.
   - **Client-side tool prefixing:** `tdaq_runtime/agent/bridge.py` supports an optional `tool_prefix=f"{service_id}__"` argument so a future multi-service host can mount `is_live__list_partitions` and `is_archive__list_partitions` without collisions or changes inside individual servers.
   - **Structured clarification & abstention fields in envelopes:** `available=False` errors (`possible_typo`, `partition_not_in_is`, `server_required`, `too_many_objects`) return machine-readable `reason` + real option arrays, and `ProvenanceEnvelope` includes `vocabulary`, `tier`, `caveats`, and `not_answered`. Today the CLI + `--history on` + 3-stage clarification funnel handles follow-ups and clarifications naturally; in Phase 3 a Web API or orchestrator consumes those exact fields for clickable chips and cross-service routing.
3. **Explicitly defer Phase 3 infrastructure (no empty code folders):**
   - Do **not** create `apps/orchestrator/`, `apps/api/`, `apps/web/`, `services/pmg/`, `services/config_oks/`, or `services/ers/` until their explicit triggers are met:
     - **New service folder:** Trigger = assigned team + read-only backend credentials + verified schema ([ADDING_A_SERVICE.md](../ADDING_A_SERVICE.md)).
     - **Unified orchestrator, router (`<= 15` tools/turn) & disagreement detector:** Trigger = 3rd MCP service enters active development OR supervisor requests single-chat cross-service queries.
     - **FastAPI + CERN OIDC + React Web UI + clickable clarification chips:** Trigger = approved shifter web deployment and CERN OKD/SSO target.

## Alternatives Considered

- **Build orchestrator, Redis, OIDC, React UI, and a `PendingClarification` state machine immediately (RFC-001 P2):** Overbuilt for 2 CLI services; risks brittle reply-classifier heuristics (`Direct`/`Partial`/`Pivot`), dual-memory drift between `WorkingMemory` and dialogue history, and rewrites once CERN OKD/SSO and PMG/OKS/ERS requirements are finalized.
- **Create empty placeholder directories now:** Empty scaffolds rot quickly and imply interfaces that have not been validated against real backends.

## Consequences

- **Positive:** Teams stay focused on high-impact reliability and clean workspace foundations today while preserving a zero-rewrite, purely additive path to 5 services and a Web UI.
- **Tradeoff:** Cross-service follow-ups in a single chat window and clickable UI chips are unavailable until Phase 3 is triggered; `--history off` remains strictly single-turn stateless by design for reproducible benchmarking.
