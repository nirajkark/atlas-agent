# ADR-002: Strict `available=False` for Absent/Unknown Live Partitions

- **Status:** Accepted (Target — Implement in Phase 1)
- **Supersedes:** Commit `5632b6e` (`daq1: a partition absent from IS is "not running", not an input error`)
- **Baseline References:** `daq1/validation.py` (L25–38), `daq1/server.py` (L359–389, L642–644), `common/tdaq_common/provenance.py` (L4), `daq1/tests/test_server.py` (L186)

## Context

On branch `testing` (`a47a8fd`), commit `5632b6e` turns any non-placeholder partition name absent from Webis (`partition_not_in_is`) into `available=True, present_in_is=False, state=None, running=False` inside `get_run_state` and `get_partition_overview`, with `header: "<name> is not running (RC state=NONE)"`. Prompt rule 8 (`daq1/agent.py` L53) instructs the model to lead with `header`.

This causes two verified hazards:
1. **Misspelled or bogus partition names are reported as `"not running"`:** Inputs such as `"ATLASs"`, `"ATLS"`, `"ATLAS's"`, or `"4"` produce `available=True, running=False` (`"ATLASs is not running (RC state=NONE)"`), even though Webis never confirmed such a partition exists.
2. **Contract contradiction:** `common/tdaq_common/provenance.py` (L4) explicitly requires `available: false means no value (reason and detail say why); never "not running"`. Reporting `available=True` for an absent partition breaks that invariant across services (`daq2` always returns `available=False` for unknown partitions).

## Decision

In `services/is_live`, **never infer `"not running"` for a partition absent from live Webis**:
1. Remove `_not_in_is()`'s `available=True, running=False` synthesis from `get_run_state` and `get_partition_overview`.
2. In `validation.resolve_partition()` (backed by `tdaq_runtime.core.normalization`):
   - Strip trivial possessive wrappers (e.g. `"ATLAS's"` → `"ATLAS"`) before case-insensitive matching against live Webis partitions.
   - If the cleaned name is within Levenshtein edit distance `<= 2` of one or more live partitions (e.g. `"ATLASs"`, `"ATLS"`, `"intial"`), return:
     `{"available": False, "reason": "possible_typo", "requested": cleaned, "suggestions": [...], "available_partitions": [...]}`.
   - Otherwise, return:
     `{"available": False, "reason": "partition_not_in_is", "requested": cleaned, "detail": "Partition ... is not currently present in IS (Webis).", "available_partitions": [...]}`.
3. Update `is_live` prompt and tests (`test_server.py` L186) so the assistant reports strictly what Webis observed (not present in IS, or asks *"Did you mean ATLAS?"* on `possible_typo`) without asserting a Run Control state for an unverified name.

## Alternatives Considered

- **Keep `not running` for plausible absent partitions and add only a typo guard:** Closer to `ATLAS.js`'s UI behavior for a known partition name, but still allows arbitrary invented names (e.g. `"MyFakePartition"`) to receive `available=True, running=False` and preserves the `provenance.py` contract contradiction.

## Consequences

- **Positive:** Zero false `"ATLASs is not running"` or `"4 is not running"` replies; `is_live` and `is_archive` share the exact same `available=False` provenance invariant; typo clarification works cleanly via structured `suggestions`.
- **Tradeoff:** If an operator asks about a real partition that is currently torn down and absent from Webis, the assistant reports *"Partition X is not currently present in IS (Webis)"* (with the active partition list) rather than asserting *"X is not running (RC state=NONE)"*.
