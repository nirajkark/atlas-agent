# DAQ-1 — Live Information Service (IS via Webis)

Standalone read-only MCP server (`server.py`) and CLI agent (`agent.py`) for querying **current** ATLAS Information Service (IS) data through Webis.

- **Scope:** Strictly live IS via Webis (TDAQ-release agnostic; PMG is not involved).
- **Validation:** Every partition-scoped tool requires `partition` explicitly (no default to `ATLAS`) and validates partition and IS server names case-insensitively against Webis. `list_is_objects` requires an explicit `server` and returns an error with the list of real servers if omitted.
- **Tools:** `list_partitions`, `list_is_servers`, `list_is_objects`, `read_is_object`, `get_run_state`, `get_controllers`, `get_run_info`, `get_run_timing`, `get_event_counters`, `get_partition_overview`.

## Usage

```bash
# Interactive (history ON by default)
uv run python agent.py -v -w http://127.0.0.1:8080

# Single question, verbose (prints LLM request timestamps + Webis GET URLs)
uv run python agent.py -v -q "What is the current Run Control state of partition initial?"

# Disable conversation history for reproducibility tests
uv run python agent.py --no-history -v -m <gateway-model>
```

## Offline Tests

```bash
uv run pytest tests
```
