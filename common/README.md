# `tdaq-common` — Reusable Read-Only MCP Framework (DAQ-WP2)

Shared building blocks reused by every DAQ MCP server and CLI agent (`daq1/`, `daq2/`, and future DAQ-WP4 services):

- `servers.py` — `@read_only_tool` decorator (read-only MCP annotations, structured error conversion, 64 KB output caps, per-call HTTP query capture for `-v`, optional JSONL server audit log).
- `validation.py` — empty/placeholder argument rejection, case-insensitive name matching against live backend lists, accidental table/terminal-paste detection, and multi-line terminal input (`read_terminal_input`). *(Greeting and tool-meta regex filters were removed in commit `0ee96a2`.)*
- `bridge.py` — exposes MCP server tools to LangGraph and prints backend HTTP queries + latency in `-v` mode.
- `checks.py` — shared agent loop (table-paste guard, `VerboseLLMCallback` printing UTC + CERN timestamps on every LLM request, one retry when a reply states telemetry without a tool call, malformed/5xx retry handling, grounding check that marks `[Check: ...]` without rewriting).
- `grounding.py`, `tdaq.py`, `vocabulary.py`, `keys.py`, `provenance.py`, `trace.py` — shared verification, dual-zone time formatting, TDAQ vocabulary, credentials, provenance validation, and JSONL tracing.

> **Target Production Refactor:** See [docs/PRODUCTION_ARCHITECTURE.md](../docs/PRODUCTION_ARCHITECTURE.md) and [ADR-003](../docs/adr/ADR-003-contracts-runtime-split.md) for the planned split of `common/` into `packages/tdaq-contracts` + `packages/tdaq-runtime` (`core/`, `guardrails/`, `agent/`).

## Offline Tests

```bash
uv run --directory daq1 pytest ../common/tests
```
