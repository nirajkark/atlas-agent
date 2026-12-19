# ADR-004: WP2 Semantic Vocabulary Registry & CI Collision Test

- **Status:** Accepted (Target — Implement in Phase 1)
- **References:** [WP1-RunControl-ProcessManagement.md §6](../wp1/WP1-RunControl-ProcessManagement.md#L678-L741) · [WP2-LiteratureReview-AgenticArchitectures.md §7.3, §8.2, §8.4](../wp2/WP2-LiteratureReview-AgenticArchitectures.md#L257-L345)

## Context

The WP1 Run Control / Process Management study established that ATLAS TDAQ exposes three distinct state vocabularies (`rc.fsm`, `rc.supervision`, and `pmg.process`) that share **six colliding token names** with divergent operational meanings:

| Token | `rc.fsm` (`RCStateInfo.state`) | `rc.supervision` (`DAQApplicationInfo.status`) | `pmg.process` (`PMGPublishedProcessData.state`) | Conflation Risk |
|---|---|---|---|---|
| `RUNNING` | Taking physics data | — (uses `UP`) | OS process alive | **Severe** — all processes can be alive while taking zero data |
| `ABSENT` | Default / unknown | No longer running, cause undetermined | — | **Severe** — "no info" vs. "died for unknown reason" |
| `NOTAV` | — | Initial or PMG unreachable | No information | Moderate |
| `REQUESTED` | — | RC asked PMG to start | PMG received request | Low |
| `EXITED` | — | RC observed exit | Exited normally with code | Moderate (RC loses crash signal vs. `SIGNALED`) |
| `FAILED` | — | Failed to start | Failed to start (published as `"failure"`) | Low |

WP2 §7.3 demonstrated that system-prompt prose cannot fix this collision: once a tool returns bare `state: "RUNNING"`, the semantic distinction is lost before generation, cannot be unit-tested, and drifts across five service prompts.

## Decision

Implement the **Semantic Vocabulary Registry** and **CI Collision Test** early in `packages/tdaq-contracts/src/tdaq_contracts/vocabularies.py` (Phase 1):
1. Define typed `VocabularyId` (`rc.fsm`, `rc.supervision`, `pmg.process`, `ers.issue`, `is.generic`, `oks.config`) and frozen `StateToken(vocabulary, name, display, code, meaning)` records.
2. Require every state-bearing MCP tool envelope (`ProvenanceEnvelope`) to declare its `vocabulary` field (`is_live` and `is_archive` Run Control tools emit `vocabulary="rc.fsm"`).
3. Enforce equality by `(vocabulary, name)` so `StateToken("rc.fsm", "RUNNING") != StateToken("pmg.process", "RUNNING")` by construction.
4. Add `packages/tdaq-contracts/tests/test_collision.py` as a **blocking CI gate** seeded with all six WP1 collisions: for every pair of registered vocabularies, assert that colliding tokens never compare equal and every colliding name carries a distinct, explicitly registered meaning string. Any new service introducing an undeclared collision fails CI.

## Alternatives Considered

- **Wait until `services/pmg` is built:** Delays adding ~150 lines of pure Python until after `is_live` and `is_archive` tool schemas have already hardened, forcing a breaking envelope migration later.
- **Document collisions only in system prompts:** Explicitly rejected in WP1 §6 and WP2 §7.3 because prompt conventions are untestable and fragile on 20B models.

## Consequences

- **Positive:** Makes vocabulary collisions structurally unrepresentable before `pmg` even begins; unlocks deterministic cross-service disagreement detection in Phase 3; makes WP2's core research claim directly testable in CI.
- **Tradeoff:** Minimal — adds one small pure-Python module (`~150 LOC`) with zero runtime latency overhead.
