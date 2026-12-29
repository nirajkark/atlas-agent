# `tdaq-is-archive` — Archived ATLAS Information Service (P-BEAST) MCP Server

Pure **Process 1** read-only MCP server (`tdaq-is-archive-server`) for querying **archived** ATLAS TDAQ Information Service data via the P-BEAST REST API (Tier 2).

- **Zero LLM / guardrail / TTY dependencies:** Depends only on `tdaq-contracts`, `tdaq-server-core`, `fastmcp`, and `httpx` (enforced by `import-linter`).
- **Interactive CLI:** Lives separately in [`apps/cli/`](../../apps/cli/README.md) (`uv run tdaq-is-archive`) and communicates with this server strictly over MCP (`stdio` or Streamable HTTP).
- **Strictly read-only & factual:** All 18 MCP tools carry `EffectClass.READ` or `EffectClass.READ_HEAVY`, MCP read-only annotations, `tier=2`, and semantic vocabulary tags (`is.generic`, `rc.fsm`).
- **Strict validation:** Case-insensitive partition and class validation (300 s cache) with no silent `ATLAS` default; strict ISO-8601 + explicit timezone/DST checking (`MAX_WINDOW = 2h`) in `domain/timeutil.py`.
- **Tools (18 in `full` profile; 13 in `run_control` profile):**
  - **Discovery (`tools/discovery.py`):** `pbeast_health`, `list_partitions`, `list_classes`, `list_attributes`, `list_objects`, `list_known_series`, `get_series`
  - **Run Control (`tools/run_control.py`):** `get_state_at`, `get_run_at`, `get_controllers_at`
  - **History (`tools/history.py`):** `get_state_transitions`, `get_rc_commands`, `get_state_durations`
  - **Metrics & LHC (`tools/metrics.py`, `full` profile only):** `get_counter_change`, `get_rates_at`, `get_rate_statistics`, `get_stream_rates_at`, `get_lhc_at`

## Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `PBEAST_URL` | `https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api` | Base URL of the P-BEAST REST API (`http://` or `https://`). |
| `PBEAST_CA_BUNDLE` | Bundled `certs/cern-ca.pem` | Path to CA certificate bundle used to verify TLS to P-BEAST. |
| `TDAQ_SERVER_LOG` | *(unset)* | Optional JSONL audit log file path recording tool call timings and availability. |

## Running the MCP Server

```bash
# Default stdio transport, full profile (all 18 tools)
uv run tdaq-is-archive-server --transport stdio --profile full

# Streamable HTTP transport on a custom host/port
uv run tdaq-is-archive-server --transport http --host 127.0.0.1 --port 8002

# Run-control focused profile (13 tools: discovery + run_control + history, omitting metrics)
uv run tdaq-is-archive-server --transport stdio --profile run_control

# Or via python -m
uv run python -m tdaq_is_archive.server --transport stdio
```

## Offline Tests

```bash
uv run pytest services/is_archive/tests
uv run tdaq-eval-offline --scope is_archive
```
