# ADR-005: Four-Value Effect Taxonomy

- **Status:** Accepted
- **Scope:** `packages/contracts/src/tdaq_contracts/effects.py`, `packages/server_core/src/tdaq_server_core/tooling.py`, `services/*/tests/test_tools.py`

## Context

ATLAS TDAQ MCP servers must enforce strict read-only safety while still distinguishing lightweight single-object reads from potentially expensive fan-out or archive scans — and reserving explicit classifications for stateful subscriptions or mutations if ever considered in future non-read-only builds.

## Decision

1. Define a four-value `EffectClass(str, Enum)` in `tdaq_contracts.effects`:
   - `READ` (`"read"`): No side effects; bounded single-object or metadata lookup.
   - `READ_HEAVY` (`"read-heavy"`): No side effects; multi-object fan-out or archive scan requiring explicit bounds (`MAX_CONTROLLERS`, `MAX_WINDOW`, `LAST_N_MAX_CHUNKS`) and structured `caveats` when truncated or capped.
   - `SUBSCRIBE` (`"subscribe"`): Stateful server-side stream or subscription (**refused in read-only builds**).
   - `MUTATE` (`"mutate"`): Modifies TDAQ or OS process state (**refused in read-only builds**).
2. Enforce `ALLOWED_READ_ONLY_EFFECTS = frozenset({EffectClass.READ, EffectClass.READ_HEAVY})` inside `tdaq_server_core.tooling.read_only_tool()` via `validate_read_only_effect()`. Attempting to register a `SUBSCRIBE` or `MUTATE` tool raises `ValueError` at server startup.
3. Attach standard MCP read-only annotations (`READ_ONLY_ANNOTATIONS`: `readOnlyHint=True`, `destructiveHint=False`, `idempotentHint=True`, `openWorldHint=True`) to every registered tool and store `_tdaq_effect` on each wrapped callable so WP2 protocol-surface tests verify every exposed tool automatically.

## Consequences

- Every tool in `services/is_live` (10 tools) and `services/is_archive` (18 tools) declares its operational cost class explicitly and cannot silently introduce mutations or subscriptions.
- Downstream orchestrators and FastAPI middleware can apply distinct timeouts, concurrency limits, or UI badges to `READ` vs. `READ_HEAVY` tools without hardcoding tool names.
