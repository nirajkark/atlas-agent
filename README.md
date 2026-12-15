# MCP Servers for ATLAS Online Services

Research, shared reliability tooling, and read-only [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) servers + LangGraph agents that let ATLAS TDAQ shifters query **live** and **archived** operational data in plain English.

```text
Shifter (CLI / Web UI)
  │
  ▼
Combined Assistant (`assistant/`) or Single-Half Agent + `tdaq-common` <──HTTPS──> CERN AI Gateway (aigw.cern.ch)
  │  MCP over stdio (read-only)
  ├──► DAQ-1 MCP Server (`now_*`, 14 tools) ──HTTP/SSH tunnel──► webis_server ──► IS (current live state)
  └──► DAQ-2 MCP Server (`past_*`, 30 tools) ──HTTPS + CERN CA──► P-BEAST REST API (historical time-series archive)
```

---

## Repository Layout

| Path | Contents |
|---|---|
| `assistant/` | **Combined Assistant (Stage 4–5):** One FastMCP server (44 tools: `now_*` + `past_*`), Setups A/B/C, unified Web UI, routing & statistical benchmarks — see [assistant/README.md](assistant/README.md) |
| `daq1/` | **DAQ-1:** Read-only FastMCP server (14 tools) + agent + VCR.py replay recorder for **current** IS data via Webis — see [daq1/README.md](daq1/README.md) |
| `daq2/` | **DAQ-2:** Read-only FastMCP server (30 tools) + agent + local Web UI + replay benchmark for **archived** P-BEAST data — see [daq2/README.md](daq2/README.md) |
| `common/` | **`tdaq-common`:** Shared Python package (MCP→LangChain bridge, API key loader, grounding/retry checks, provenance schema, tracing) — see [common/README.md](common/README.md) |
| `docs/` | WP1/WP2 studies, architecture guide, audit reports, and problem resolution log |
| `plan/` | Project analysis, research plan, Stage 4 design, references, and upgrade roadmap |
| `ref/` | *Not in the public repo (gitignored).* Local copy of CERN-internal reference material (`ATLAS.html`, `ATLAS.js`, project instructions) |

---

## Prerequisites & One-Time Setup

1. **Python 3.13+ and [`uv`](https://docs.astral.sh/uv/):**
   ```bash
   uv --version
   ```
2. **CERN account (`<username>`)** and optional **eduVPN** (`https://eduvpn.docs.cern.ch/`):
   - **DAQ-1** works either with eduVPN (direct SSH to the VM) or without eduVPN (jumping through `lxplus.cern.ch`).
   - **DAQ-2** connects directly over HTTPS to CERN's P-BEAST server (requires eduVPN; an offline simulator is included for demos without VPN).
3. **CERN AI Gateway API Key (`aigw.cern.ch`):**
   - Create a virtual key (starting with `sk-`) under Team `sandbox` → Models `All Team Models`.
   - Save it in `daq1/.env` (or `daq2/.env`, or export `AIGW_API_KEY`) **without quotes** and restrict file permissions so only your user can read it:
     ```bash
     echo "AIGW_API_KEY=sk-your-key-here" > daq1/.env
     chmod 600 daq1/.env
     ```
   *(Both `daq1` and `daq2` automatically search the environment, `daq2/.env`, and `daq1/.env` via `tdaq_common.keys`.)*

---

## Running DAQ-1 (Live IS Data via Webis)

Webis runs read-only on `<daq1-vm>` bound to localhost (`127.0.0.1:8080` for the shared testbed, `127.0.0.1:8081` for the standalone private partition).

### 1. Open the SSH tunnel (run on your laptop, not on `lxplus`)

**Without eduVPN (jumping through `lxplus.cern.ch`):**
```bash
ssh -N -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes \
    -J <username>@lxplus.cern.ch \
    -L 8080:127.0.0.1:8080 \
    -L 8081:127.0.0.1:8081 \
    <username>@<daq1-vm>
```

**With eduVPN (direct — omit `-J <username>@lxplus.cern.ch`):**
```bash
ssh -N -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes \
    -L 8080:127.0.0.1:8080 \
    -L 8081:127.0.0.1:8081 \
    <username>@<daq1-vm>
```

> **Note:** `-N` tells SSH not to open an interactive shell. Once connected, the terminal will sit silently — leave it open and run the commands below in a **second terminal on your laptop**.

Verify the tunnel from your second terminal:
```bash
curl -s "http://127.0.0.1:8080/info/current?format=json"
```
This should print a JSON list of active partitions (e.g., `["initial", ...]`).

*(If `curl -v` shows `Connection reset` / `Empty reply`, SSH into `<daq1-vm>` and check `pgrep -af webis_server`; if not running, start it read-only as documented in [daq1/README.md](daq1/README.md).)*

### 2. Sync dependencies, test, and run the DAQ-1 agent

```bash
cd daq1
uv sync
uv run pytest                                                    # offline unit tests (no network)

# Test the MCP server directly (no LLM key needed):
uv run fastmcp list server.py
uv run fastmcp call server.py list_partitions
uv run fastmcp call server.py get_run_state partition=initial

# Run the LangGraph agent:
uv run python agent.py -v                                        # interactive chat (-v shows tool calls)
uv run python agent.py -v -q "What partitions are currently up?" # single question
uv run python agent.py -m qwen3.8-27b-fp16 -v                    # choose another gateway model

# Point at the standalone partition on port 8081:
uv run python agent.py -w http://127.0.0.1:8081 -v -q "What is the current status of the mytest_daq1 partition?"

# Browser MCP Inspector & live evaluations:
uv run fastmcp dev inspector server.py
uv run python eval_agent.py
```

Set `WEBIS_URL` (or pass `-w URL`) to target another Webis endpoint (default `http://127.0.0.1:8080`).

---

## Running DAQ-2 (Historical P-BEAST Archive)

DAQ-2 talks directly to CERN's P-BEAST REST API over HTTPS using the bundled CERN CA chain (`daq2/certs/cern-ca.pem`) — **no SSH tunnel and no SSO login required** (just eduVPN).

### 1. Sync dependencies and run offline tests

```bash
cd daq2
uv sync
uv run pytest                        # DAQ-2 offline unit tests
uv run pytest ../common/tests        # shared tdaq-common tests
```

### 2. Run the MCP server, CLI agent, or Local Web UI (eduVPN on)

```bash
cd daq2

# Check P-BEAST reachability and verify catalog series:
uv run python probe.py

# Call an MCP tool directly (no LLM key needed):
uv run fastmcp list server.py
uv run fastmcp call server.py get_state_at partition=ATLAS time=2025-10-20T08:00 timezone=CERN
uv run fastmcp call server.py get_ros_at partition=ATLAS time=2025-10-20T08:19:30 timezone=CERN metric=ros_request_rate

# Run the LangGraph agent:
uv run python agent.py -v -q "Was ATLAS running around 08:00 CERN time on 20 October 2025?"
uv run python agent.py -v            # interactive chat

# Launch the local inspection Web UI (http://127.0.0.1:8765, localhost only):
uv run python ui.py
```

### 3. Offline Demo (No VPN Needed)

Start the built-in P-BEAST simulator (serves invented data for partition `SIM_ATLAS`) in one terminal, then point `agent.py` or `ui.py` at it:
```bash
# Terminal 1:
cd daq2 && uv run python sim_pbeast.py

# Terminal 2:
cd daq2 && PBEAST_URL=http://127.0.0.1:8090 uv run python ui.py
```

### 4. Automated Verification & Replay Benchmarks

```bash
cd daq2
uv run python check_llm.py -n 6 -s 1     # random 2025 times checked against plain curl
uv run python eval_agent.py              # fixed evaluation suite -> daq2/evals/
uv run python bench/run.py --split dev   # replay benchmark (see daq2/bench/README.md)
```

---

## Running the Combined Assistant (Live IS + Archived P-BEAST)

```bash
cd assistant
uv sync
uv run pytest -q                                                   # offline unit tests
uv run python server.py                                            # combined 44-tool MCP server (stdio)
uv run python agent.py -v                                          # interactive chat (now_* + past_*)
uv run python agent.py --setup router -v -q "Is ATLAS running now, and was it at 08:00 CERN time on 20 October 2025?"
uv run python ui.py                                                # unified local Web UI (http://127.0.0.1:8765)
uv run python demo_ui.py                                           # supervisor demo console with live ON vs OFF compare
```

See [assistant/README.md](assistant/README.md) for Stage 4 setups (`single`, `router`, `multi`), paired comparison benchmarks (`bench.compare`), and replay options (`WEBIS_REPLAY`, `PBEAST_REPLAY`, `TDAQ_MEANING`).

---

## Using the MCP Servers from External MCP Clients

The standalone servers (`daq1/`, `daq2/`) and the combined server (`assistant/`) all speak standard MCP over `stdio` and can be registered in any MCP client (Claude Desktop, Cursor, etc.):

```json
{
  "mcpServers": {
    "atlas-tdaq": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/atlas-agent/assistant", "python", "server.py"],
      "env": { "WEBIS_URL": "http://127.0.0.1:8080" }
    },
    "atlas-is": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/atlas-agent/daq1", "python", "server.py"],
      "env": { "WEBIS_URL": "http://127.0.0.1:8080" }
    },
    "atlas-pbeast": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/atlas-agent/daq2", "python", "server.py"]
    }
  }
}
```

---

## Core Design & Safety Rules

- **Read-only by construction:** Every tool carries `readOnlyHint: true`; Webis runs without `-W`; control requests are explicitly refused.
- **No fabricated values:** Missing or unreachable data returns `available: false` with a machine-readable reason; archived missing data is never reported as `"not running"`.
- **Grounded & traceable:** Tool outputs include source URLs/series IDs and timestamps; `tdaq-common` verifies that numbers and clock times in the final reply match tool results.
- **Bounded queries & explicit timezones (DAQ-2):** Hard 2-hour maximum window, raw data (`readRawData=true`), strict timezone/DST validation, and CERN CA TLS verification.

---

## Troubleshooting

- **`curl: (7) Failed to connect to 127.0.0.1 port 8080: Connection refused`**: The SSH tunnel is not running on your laptop (make sure you ran the `ssh -N -L ...` command locally, not inside `lxplus`).
- **`401 - LiteLLM Virtual Key expected ... expected to start with 'sk-'`**: Check that `AIGW_API_KEY` in `.env` is your secret `sk-...` virtual key with **no quotes** (`AIGW_API_KEY=sk-...`, not `AIGW_API_KEY="sk-..."`).
- **P-BEAST timeout / unreachable**: Ensure eduVPN is active, or use `sim_pbeast.py` for offline testing.
