# `tdaq-common` — Reusable Read-Only MCP Framework (DAQ-WP2)

Shared building blocks reused by every DAQ MCP server and CLI agent (`daq1/`, `daq2/`, and future DAQ-WP4 services):

- `servers.py` — `@read_only_tool` decorator (read-only MCP annotations, structured error conversion, 64 KB output caps, per-call HTTP query capture for `-v`, optional JSONL server audit log).
- `validation.py` — empty/placeholder argument rejection, case-insensitive name matching against live backend lists, accidental table-paste detection, greeting & tool-meta detection.
- `bridge.py` — exposes MCP server tools to LangGraph and prints backend HTTP queries + latency in `-v` mode.
- `checks.py` — shared agent loop (table-paste guard, `VerboseLLMCallback` printing UTC + CERN timestamps on every LLM request, one retry when a reply states telemetry without a tool call, retry handling, grounding check that marks but never rewrites).
- `grounding.py`, `tdaq.py`, `keys.py`, `provenance.py`, `trace.py` — shared verification, time formatting, credentials, and tracing.

## Offline Tests

```bash
uv run --directory daq1 pytest ../common/tests
```
