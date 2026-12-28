# `tdaq-is-live` — Live Information Service (IS via Webis)

Read-only MCP server (`tdaq-is-live-server`) and CLI agent (`tdaq-is-live`) for querying **current** ATLAS Information Service (IS) data through Webis.

- **Scope:** Strictly live IS via Webis (`GET`-only, TDAQ-release agnostic, no PMG).
- **Zero LLM dependencies in base install:** The MCP server depends only on `tdaq-contracts`, `tdaq-server-core`, `fastmcp`, and `httpx`. The LangGraph CLI agent is behind the `cli` extra (`tdaq-is-live[cli]`).
- **Tools (10 total):**
  - **Discovery:** `list_partitions`, `list_is_servers`, `list_is_objects`, `read_is_object`
  - **Run Control & RunParams:** `get_run_state`, `get_controllers`, `get_run_info`, `get_run_timing`, `get_partition_overview`
  - **Counters (`full` profile only):** `get_event_counters`

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `WEBIS_URL` | `http://127.0.0.1:8080` | Base HTTP(S) URL of the Webis server |
| `WEBIS_TZ` | `Europe/Zurich` | Timezone used to interpret IS timestamps |
| `WEBIS_TIMEOUT` | `15.0` | Default HTTP GET timeout in seconds |
| `AIGW_API_KEY` | *(required for CLI)* | CERN AI Gateway API key (env, repo `.env`, or `services/is_live/.env`) |

## Running the MCP Server

```bash
# Default: stdio transport, full tool profile (all 10 tools)
tdaq-is-live-server --transport stdio --profile full

# Streamable HTTP transport on a custom host/port with run_control profile (9 tools, no DF counters)
tdaq-is-live-server --transport http --host 127.0.0.1 --port 8001 --profile run_control
```

## Running the CLI Agent

```bash
# Interactive REPL (history ON by default, live snapshot stamping enabled)
tdaq-is-live -v -w http://127.0.0.1:8080

# Single question, verbose (prints LLM timestamps and Webis GET URLs)
tdaq-is-live -v -q "What is the current Run Control state of partition initial?"

# Run with the run_control profile and history disabled
tdaq-is-live --profile run_control --no-history -m gpt-oss-20b
```
