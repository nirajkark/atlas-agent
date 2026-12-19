# ADR-005: Four-Value Tool Effect Taxonomy (`read`, `read-heavy`, `subscribe`, `mutate`)

- **Status:** Accepted (Target — Implement in Phase 1)
- **Baseline Reference:** `common/tdaq_common/servers.py` (L23: `READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}`)
- **References:** [WP1-RC/PMG §8.2](../wp1/WP1-RunControl-ProcessManagement.md#L844) · [WP1-IS §10.3](../wp1/WP1-InformationService.md#L553) · [WP1-ERS §10.4](../wp1/WP1-ErrorReportingSystem.md#L687) · [WP2 §8.5](../wp2/WP2-LiteratureReview-AgenticArchitectures.md#L346-L360)

## Context

On branch `testing` (`a47a8fd`), `common/tdaq_common/servers.py` uses a binary read-only flag (`READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}`, omitting `destructiveHint` and `idempotentHint`). All three WP1 studies independently showed that a binary `read` / `mutate` split is insufficient across ATLAS TDAQ's five services:
- **Fan-out read tools** (`is_live` `list_partitions(include_states=True)` and `get_controllers`, `is_archive` `get_controllers_at` and `get_stream_rates_at`, future `ers` `find_issues`) have zero side effects, but can impose heavy backend load or flood context windows unless explicitly bounded and audited.
- **Subscription tools** (future `pmg` `link_client`, `is_live` `watch_is_object` SSE, `ers` `subscribe_live` MTS) do not change detector state, yet allocate persistent server-side worker threads/connections that can be evicted or degrade production pipelines.
- **Mutation tools** (RC transitions, PMG signals/spawns) change system state and are permanently out of scope for read-only builds.

## Decision

Define `EffectClass` in `packages/tdaq-contracts/src/tdaq_contracts/effects.py` and require every tool registered via `tdaq_runtime.core.tooling.read_only_tool` to declare its effect:

| `EffectClass` | Semantics | Read-Only Platform Behavior | Examples |
|---|---|---|---|
| `read` | No side effects, bounded cost | Permitted (`readOnlyHint=True, destructiveHint=False, idempotentHint=True`) | `get_run_state`, `get_state_at`, `read_is_object`, `summarise_issues` |
| `read-heavy` | No side effects, multi-object fan-out or archive scan | Permitted with mandatory bounds (controller caps, 2 h cap, narrowing predicates, 64 KB cap) + structured `caveats` when truncated | `list_partitions(include_states=True)`, `get_controllers`, `get_controllers_at`, `get_stream_rates_at`, future `find_issues` |
| `subscribe` | Allocates persistent server-side subscription/stream state | **Refused by construction at registration time** in read-only builds | Future `watch_is_object`, `subscribe_live`, `link_client` |
| `mutate` | Changes TDAQ or OS process state | **Refused by construction at registration time** in read-only builds | Out of scope (RC commands, PMG restarts) |

Protocol-surface CI probes in every service verify every registered tool carries a valid `EffectClass` in `{"read", "read-heavy"}` and full MCP read-only annotations (`readOnlyHint=True`, `destructiveHint=False`, `idempotentHint=True`).

## Alternatives Considered

- **Keep binary `readOnlyHint=True` only:** Fails to distinguish bounded cheap reads from fan-out queries or stateful live subscriptions, forcing decorator changes when `pmg` and `ers` arrive.

## Consequences

- **Positive:** Prevents accidental registration of stateful subscriptions or mutations; documents backend-load risk directly on tool metadata; aligns all 5 services with WP2 §8.5 and dos Reis & Dravid [14] Principle 5/7.
- **Tradeoff:** Negligible (~20 lines in `tdaq-contracts` + one decorator argument).
