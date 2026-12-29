# ADR-004: Semantic Vocabularies and Collision Gate

- **Status:** Accepted
- **Scope:** `packages/contracts/src/tdaq_contracts/vocabularies.py`, `packages/contracts/tests/test_collision.py`, `evals/src/tdaq_evals/offline.py`

## Context

WP1 studies of ATLAS TDAQ subsystems identified six state-token names that appear with **different operational meanings** across subsystems:

| Colliding Token | Vocabularies | Why Conflation Is Dangerous |
|---|---|---|
| `RUNNING` | `rc.fsm`, `pmg.process` | `rc.fsm:RUNNING` means a partition is taking run/physics data; `pmg.process:RUNNING` only means an OS process is alive. |
| `ABSENT` | `rc.fsm`, `rc.supervision` | `rc.fsm:ABSENT` means no RC state information; `rc.supervision:ABSENT` means RC supervision reports the application is no longer running with undetermined cause. |
| `NOTAV` | `rc.supervision`, `pmg.process` | `rc.supervision:NOTAV` may indicate PMG unreachability; `pmg.process:NOTAV` (`not defined`) means PMG holds no OS process state. |
| `REQUESTED` | `rc.supervision`, `pmg.process` | Distinct sides of the RC ↔ PMG start handshake. |
| `EXITED` | `rc.supervision`, `pmg.process` | `rc.supervision:EXITED` does not distinguish clean exit from crash; `pmg.process:EXITED` means normal exit with an exit code (`SIGNALED` is crash). |
| `FAILED` | `rc.supervision`, `pmg.process` | RC cached supervision failure vs. PMG OS launch failure (`failure`). |

Representing these as bare strings allows tools, guardrails, and downstream orchestrators to silently conflate states across subsystems.

## Decision

1. Define canonical `VocabularyId` values in `tdaq_contracts.vocabularies`: `rc.fsm`, `rc.supervision`, `pmg.process`, `ers.issue`, `is.generic`, and `oks.config`.
2. Represent every state or severity token as a frozen Pydantic `StateToken(vocabulary, name, display, code, meaning)` so colliding tokens from different vocabularies never compare equal (`get_token(VocabularyId.RC_FSM, "RUNNING") != get_token(VocabularyId.PMG_PROCESS, "RUNNING")`).
3. Maintain an explicit `DECLARED_COLLISIONS` registry and enforce `find_collisions() == DECLARED_COLLISIONS` in both unit tests (`test_collision.py`) and the Tier 1 offline PR gate (`tdaq-eval-offline`). Any new vocabulary entry that introduces an undeclared collision fails CI immediately.
4. Require tool responses in `ProvenanceEnvelope` v1.0 to carry their owning `vocabulary` tag (`rc.fsm`, `is.generic`, etc.).

## Consequences

- Cross-vocabulary token conflation is caught statically in CI rather than silently misleading operators.
- Future WP4 MCP servers (PMG, ERS, OKS) can reuse the same vocabulary registry and collision gate without redefining state semantics.
