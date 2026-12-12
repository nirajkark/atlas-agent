# Assistant: one entry point for current and past data (Stage 4)

DAQ-1 answers about **now** (IS through Webis); DAQ-2 about **the past** (P-BEAST). This folder
puts both behind one assistant, so a shifter does not have to know which one to ask.

```
question -> agent (later steps) -MCP/stdio-> server.py (40 tools)
                                              ├─ now_*  = DAQ-1 server (12 tools) -> Webis -> IS
                                              └─ past_* = DAQ-2 server (28 tools) -> P-BEAST
```

## Step 1: one combined server (done)

| File | Purpose |
|---|---|
| `backends.py` | Loads `daq1/server.py` and `daq2/server.py` side by side under their own module names (both files are called `server.py`) |
| `server.py` | One FastMCP server: DAQ-1 mounted as `now_*`, DAQ-2 as `past_*`; the tools are unchanged |
| `transport.py` | Starts the combined server as a child process and forwards only the settings both halves need (`WEBIS_URL`, `WEBIS_TZ`, `PBEAST_URL`, `PBEAST_CA_BUNDLE`, `PBEAST_REPLAY`, `TDAQ_MEANING`), never the LLM key |

Checked by the tests:
- 40 tools: 12 `now_` and 28 `past_`; tools with the same name (`list_partitions`) are kept
  apart by the prefix.
- Every tool stays read-only after mounting.
- `now_` calls reach IS, `past_` calls the archive; an unreachable Webis is `available: false`.
- `TDAQ_MEANING=off` still removes DAQ-2's 8 rule tools (32 tools left).
- The reference question (ATLAS at 08:00 CERN time on 20 Oct 2025: NONE, RUNNING from
  08:16:28 CEST) end to end through the child process, on the replay (skipped without the
  untracked fixtures).

```bash
cd assistant
uv sync
uv run pytest -q
uv run python server.py          # MCP over stdio
```

## Next steps
2. Rules for "now" vs "past" (the archive lags behind; current questions go to IS).
3. Recordings of IS replies from our own partition, so DAQ-1 can be replayed too.
4. Questions that need both halves, with answer keys.
5–8. Setups A (one agent, all tools), B (pick tools first), C (coordinator and two
   specialists), compared on the same questions.
