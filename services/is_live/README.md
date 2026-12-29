# `tdaq-is-live` — Live Information Service (IS via Webis) MCP Server

Pure **Process 1** read-only MCP server (`tdaq-is-live-server`) for querying **current** ATLAS Information Service (IS) data through Webis (Tier 3).

- **Scope:** Strictly live IS via Webis (`GET`-only, TDAQ-release agnostic, no PMG).
- **Zero LLM / guardrail / TTY dependencies:** Depends only on `tdaq-contracts`, `tdaq-server-core`, `fastmcp`, and `httpx` (enforced by `import-linter`).
- **Interactive CLI:** Lives separately in [`apps/cli/`](../../apps/cli/README.md) (`uv run tdaq-is-live`) and communicates with this server strictly over MCP (`stdio` or Streamable HTTP).
- **Tools (10 in `full` profile; 9 in `run_control` profile):**
  - **Discovery (`tools/discovery.py`):** `list_partitions`, `list_is_servers`, `list_is_objects`, `read_is_object`
  - **Run Control (`tools/run_control.py`):** `get_run_state`, `get_controllers`, `get_partition_overview`
  - **RunParams (`tools/run_params.py`):** `get_run_info`, `get_run_timing`
  - **Counters (`tools/counters.py`, `full` profile only):** `get_event_counters`

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `WEBIS_URL` | `http://127.0.0.1:8080` | Base HTTP(S) URL of the Webis server |
| `WEBIS_TZ` | `Europe/Zurich` | Timezone used to interpret IS timestamps |
| `WEBIS_TIMEOUT` | `15.0` | Default HTTP GET timeout in seconds |
| `TDAQ_SERVER_LOG` | *(unset)* | Optional JSONL audit log path recording tool call timings and availability |

## Running the MCP Server

```bash
# Default: stdio transport, full tool profile (all 10 tools)
uv run tdaq-is-live-server --transport stdio --profile full

# Streamable HTTP transport on a custom host/port with run_control profile (9 tools, no DF counters)
uv run tdaq-is-live-server --transport http --host 127.0.0.1 --port 8001 --profile run_control

# Or via python -m
uv run python -m tdaq_is_live.server --transport stdio
```

## Offline Tests

```bash
uv run pytest services/is_live/tests
uv run tdaq-eval-offline --scope is_live
```
