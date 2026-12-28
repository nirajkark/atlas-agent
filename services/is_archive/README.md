# `tdaq-is-archive` — Archived ATLAS Information Service (P-BEAST)

Read-only MCP server (`tdaq-is-archive-server`) and optional CLI agent (`tdaq-is-archive`) for querying **archived** ATLAS TDAQ Information Service data via the P-BEAST REST API (Tier 2).

- **Zero LLM dependencies in the server:** The base package depends only on `tdaq-contracts`, `tdaq-server-core`, `fastmcp`, and `httpx`. Install the `cli` extra (`tdaq-is-archive[cli]`) to run the interactive CLI agent.
- **Strictly read-only & factual:** All 18 MCP tools carry `EffectClass.READ` or `EffectClass.READ_HEAVY`, MCP read-only annotations, `tier=2`, and semantic vocabulary tags (`is.generic`, `rc.fsm`).
- **Strict validation:** Case-insensitive partition and class validation (300 s cache) with no silent `ATLAS` default; strict ISO-8601 + explicit timezone/DST checking (`MAX_WINDOW = 2h`).

## Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `PBEAST_URL` | `https://vm-atlas-tdaq-cc.cern.ch/tbed/pbeast/api` | Base URL of the P-BEAST REST API (`http://` or `https://`). |
| `PBEAST_CA_BUNDLE` | Bundled `certs/cern-ca.pem` | Path to CA certificate bundle used to verify TLS to P-BEAST. |
| `AIGW_API_KEY` | *(required for CLI agent only)* | CERN AI Gateway API key (loaded from env, repo root `.env`, or `services/is_archive/.env`). |
| `TDAQ_SERVER_LOG` | *(unset)* | Optional JSONL log file path recording tool call timings and availability. |
| `TDAQ_TRACE` | *(unset)* | Optional JSONL trace file path for CLI agent runs. |
| `TDAQ_GROUNDING` | `mark` | Typed Grounding v2 mode (`mark` or `off`). |

## Running the MCP Server

```bash
# Default stdio transport, full profile (all 18 tools)
tdaq-is-archive-server --transport stdio --profile full

# Streamable HTTP transport on a custom host/port
tdaq-is-archive-server --transport http --host 127.0.0.1 --port 8002

# Run-control focused profile (discovery + run_control tools, omitting metrics)
tdaq-is-archive-server --transport stdio --profile run_control

# Or via python -m
python -m tdaq_is_archive.server --transport stdio
```

## Running the CLI Agent (`[cli]` extra)

```bash
# Interactive REPL (history ON by default; -v logs LLM timestamps and P-BEAST HTTP GET URLs)
tdaq-is-archive -v

# Single question
tdaq-is-archive -v -q "Give me the last 10 transitions of the root controller for atlas between 22:30 and 23:30 CERN time on 11 July 2025."

# Reproducible run with history disabled
tdaq-is-archive --no-history -v -m gpt-oss-20b --seed 0
```

## Offline Tests

```bash
uv run --with-editable packages/contracts \
       --with-editable packages/server_core \
       --with-editable packages/guardrails \
       --with-editable packages/agent \
       --with-editable services/is_archive[cli] \
       pytest services/is_archive/tests
```
