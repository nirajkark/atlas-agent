# Assistant: one entry point for current and past data (Stage 4)

DAQ-1 answers about **now** (IS through Webis); DAQ-2 about **the past** (P-BEAST). This folder
puts both behind one assistant, so a shifter does not have to know which one to ask.

```
question -> agent.py -MCP/stdio-> server.py (40 tools)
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

## Step 2: now vs past (done)

| File | Purpose |
|---|---|
| `prompt.py` | One prompt: routing rules, then DAQ-1's rules as `now_*` and DAQ-2's as `past_*` (reused, not copied; the two lines that send the user to the other assistant are dropped) |
| `routing.py` | Which half a tool reaches; whether a question asks about now, the past or both; the notes below |
| `agent.py` | The shared answer loop (`tdaq_common.checks`) plus the notes; command line |
| `bench/` | 30 questions labelled now / past / both, scorer (right / extra / wrong) and runner |

Routing rules (prompt): present -> `now_*`; a past time -> `past_*`; now compared with a past
time -> both, each value labelled current or archived; never call an archived value current.

The prompt asks; code checks. After every answer, `routing.notes` compares what the question
asks with the halves the tool calls reached and adds a `[Check: ...]` line when they disagree:

| Question | Tools read | Note |
|---|---|---|
| about now | only `past_*` (or the reply calls archived data "currently ...") | archived data, not the current state |
| about the past | only `now_*` | IS has no history |
| now compared with the past | one half | the comparison is incomplete |

A reply that already says its data is not live gets no note.

```bash
uv run python agent.py -v -q "Is ATLAS running now, and was it at 08:00 CERN time on 20 October 2025?"
PBEAST_REPLAY=../daq2/bench/fixtures uv run python -m bench.run_routing   # needs the AI gateway
```

## Next steps
3. Recordings of IS replies from our own partition, so DAQ-1 can be replayed too.
4. Questions that need both halves, with answer keys.
5–8. Setups A (one agent, all tools), B (pick tools first), C (coordinator and two
   specialists), compared on the same questions.
