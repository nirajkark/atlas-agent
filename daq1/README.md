# DAQ-1 — MCP server for current ATLAS IS data

A read-only [FastMCP](https://gofastmcp.com) server that lets an AI assistant answer
questions about the **current** state of ATLAS TDAQ from the Information Service (IS),
read over HTTP through **Webis**. Scope: the ATLAS Run Status page
(`../ref/ATLAS.html`, `../ref/ATLAS.js`), plus discovery tools for anything else in IS.

```
question ─► agent.py (LangGraph, LLM on CERN AI Gateway)
              │ MCP over stdio
              ▼
            server.py (FastMCP, 12 read-only tools)
              │ HTTP
              ▼
            webis.py ─► webis_server (VM, :8080) ─► IS servers (TDAQ testbed)
```

## Design rules

1. **Read-only.** Every tool is annotated `readOnlyHint`; Webis runs without `-W`.
2. **Values come from IS unchanged.** No defaults, no interpolation. Interpretations are
   limited to rules taken from ATLAS.js (e.g. `running = state == "RUNNING"`,
   `recording_enabled = value == 1`, DQ colours) and are documented per tool.
3. **Missing data is explicit.** Any failure returns `available: false` with Webis's own
   reason (`invalid_partition`, `invalid_server`, `invalid_object`, `unreachable`,
   `missing_attribute`) and the `source` URL. Panels with several values report each one
   separately, so one missing object never hides the others.
4. **Traceable.** Every value carries `source` (Webis URL) and `is_updated` (IS publish time).
5. **Times in both zones, as in DAQ-2.** IS time strings are still returned as reported
   (local time of the Webis server). Next to them, `is_updated_time`, `start_of_run_time`,
   `end_of_run_time`, `lumiblock.started` and `start_of_run.instant` give the same instant as
   `{cern_local, utc}`. This reads Webis local time as `WEBIS_TZ` (default `Europe/Zurich`;
   only checked once, UTC+1 on the dev VM on 2026-11-20), and says so in `time_basis`.
6. **Current data only.** IS has no history; tools and agent say so and point to P-BEAST.
7. **Partition not up ⇒ not running.** If IS reports `invalid_partition`, `get_run_state` /
   `get_partition_overview` return `running: false` with `running_basis` — a partition that is not
   up cannot be running (same result as ATLAS.js `printHeader()`: no state → `NONE` →
   "ATLAS is not running"). Only for that reason: if Webis is unreachable or an object is
   missing, `running` is `null` (unknown), as in DAQ-2.
8. **Root controller per partition.** `initial` uses `RunCtrl.DefaultRootController`; the
   others `RunCtrl.RootController` (shared table in `common/tdaq_common/tdaq.py`). Service
   partitions (`initial`, `initialL1CT`, `OLC`) are marked: RUNNING there means services run.
9. **Shared checks.** The answer loop, grounding mark, step limit and tool registration come
   from `common/` (see `common/README.md`), the same code as DAQ-2.
10. **Stale state ⇒ unknown.** A live root controller republishes its state every few
   minutes. If its IS update is older than 1 h (`STALE_AFTER_S`), the root controller has
   probably stopped and IS still shows its last state (seen on the dev VM: RUNNING, 19 days
   old). `get_run_state`, `get_partition_overview` and `list_partitions` then return
   `stale: true`, `stale_note` with the age, `running: null`, and a conclusion that leads
   with the warning; the agent is told never to call such a state current.

## Tools

| Tool | Run Status panel | IS objects | Live-tested on testbed |
|---|---|---|---|
| `get_run_state` | Header ("running?", Physics/StandBy mode) | `RunCtrl.RootController`, `RunParams.Ready4Physics` | ✅ (mode: offline only, not published) |
| `get_run_info` | Run number / type / recording | `RunParams.RunParams` | ✅ |
| `get_run_timing` | Run Timing | `RunParams.LumiBlock`, `RunParams.RunInfo`, `RunParams.RunParams` | ✅ |
| `get_partition_overview` | Header + run info + timing in one call | (the three above) | ✅ |
| `get_event_counters` | Counters | `DF.HLTSV.Events`, `DF.TopMIG-IS:HLT.info`, `DF.TopMIG-IS:HLT.Counters.Global` | ✅ (values 0: no events on testbed) |
| `get_trigger_config` | Trigger Configuration | `RunParams.TrigConf{SmKey,L1PsKey,HltPsKey,L1BgKey,Release}` | ⚠️ offline only (not published) |
| `get_data_quality` | Data Quality | `DQM.{ATLAS,IDBCM,LCD}` | ⚠️ offline only (DQM empty) |
| `get_beam_status` | Beam Status | `initial` / `LHC.{StableBeamsFlag,BeamEnergy}` | ⚠️ offline only (LHC empty) |
| `list_partitions` | — | `/info/current` | ✅ |
| `list_is_servers` | — | `/info/current/<p>/is` | ✅ |
| `list_is_objects` | — | `/info/current/<p>/is/<server>` | ✅ |
| `read_is_object` | — | any object (attributes + IS descriptions) | ✅ |

**Coverage:** all 23 IS values the Run Status page reads by element id (`ref/ATLAS.html`,
`ref/ATLAS.js`) are covered. Only the busy table, which ATLAS.js fetches separately, is not.

**Not covered on purpose:** the busy/deadtime panels (`L1CT.CTP.PerLumiBlock.BusyFractions`).
ATLAS.js reads them by XML position from nested structures; the object is not published on
the testbed, so its JSON shape could not be seen. Writing a parser for an unseen format
would mean guessing. The Trigger Rates tabs are P-BEAST/Grafana (DAQ-2).

## Setup

### On the VM (once)

```bash
source /cvmfs/atlas.cern.ch/repo/sw/tdaq/tools/cmake_tdaq/bin/cm_setup.sh tdaq-14-00-00
sudo dnf install -y glibc-devel kernel-headers        # ROOT/Cling needs them (webis_server)
# IS servers on the testbed call back into the VM; allow CERN-internal sources:
for net in 137.138.0.0/16 128.141.0.0/16 128.142.0.0/16 188.184.0.0/15 <testbed-private-range>; do
  sudo firewall-cmd --zone=trusted --add-source=$net; done
sudo firewall-cmd --runtime-to-permanent
nohup webis_server -p 8080 -a 127.0.0.1 > ~/webis.log 2>&1 &   # read-only, localhost only
```

Check: `is_ls -p <partition> -n RunCtrl` lists objects (if it prints
"Received nothing in the last 1000ms" for every server, the firewall is blocking).

### On the laptop (eduVPN on)

```bash
ssh -N -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes \
    -L 8080:127.0.0.1:8080 <user>@<daq1-vm>      # keep open
cd daq1
uv sync
echo "AIGW_API_KEY=..." > .env && chmod 600 .env                 # git-ignored
```

## Own standalone partition (PDF prerequisite)

A private partition `mytest_daq1` (default `PART="${USER}_daq1"`) runs on the DAQ-1 VM, isolated from the shared testbed by a
**private IPC** (`TDAQ_IPC_INIT_REF=file:~/tdaq/ipc_root.ref`), with its own Webis on port 8081.
Copy [`vm/partition.sh`](vm/partition.sh) to the VM (`~/tdaq/`) and run it there:

```bash
./partition.sh up          # private IPC + pm_part_hlt.py + setup_daq -ng + Webis :8081
./partition.sh run         # INITIALIZE -> CONFIGURE -> CONNECT -> START
./partition.sh cmd STOP    # any rc_sender command
./partition.sh state
./partition.sh down
```

From the Mac: tunnel port 8081 as well, and point the tools at it:

```bash
ssh -f -N -o ExitOnForwardFailure=yes -L 8081:127.0.0.1:8081 <username>@<daq1-vm>
uv run python agent.py -w http://127.0.0.1:8081 -q "What is the current status of the mytest_daq1 partition?"
```

Demo transcript: [`evals/20261120-own-partition-demo.md`](evals/20261120-own-partition-demo.md).

## Use

```bash
uv run pytest                                   # 39 offline tests (no network)
uv run python agent.py                          # chat; -v shows tool calls; -m <model>
uv run python agent.py -v -q "Is mytest running?"
uv run python eval_agent.py                     # live evaluation -> evals/<time>-<model>.md
uv run python eval_conversation.py -w URL       # one 10-question conversation, PDF question at #6
uv run fastmcp list server.py                   # list the tools and their descriptions
uv run fastmcp call server.py get_run_state partition=mytest   # call one tool directly
uv run fastmcp dev inspector server.py          # MCP Inspector in the browser
```

### Use the server from any MCP client (Claude Desktop, Cursor, ...)

```json
{
  "mcpServers": {
    "atlas-is": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/daq1", "python", "server.py"],
      "env": { "WEBIS_URL": "http://127.0.0.1:8080" }
    }
  }
}
```

## Files

| File | Purpose |
|---|---|
| `webis.py` | Webis HTTP client: object/partition/server/object-list reads, `WebisError` codes |
| `clock.py` | The only time source: the recording time in a replay, the real time live |
| `now_bench.py` | Builds "now" questions from the recorded scenes and runs the agent on them |
| `cassette.py` | Recorded Webis replies (VCR.py) served in place of Webis under `WEBIS_REPLAY` |
| `record.py` | Records one scene (our partition in one known state) into `bench/cassettes/<scene>.json`, with a check take and a summary |
| `check_cassette.py` | Compares a recorded scene with live Webis request by request (`--offline`: replay vs recording, no Webis) |
| `fake_webis.py` | A small local HTTP server that answers like Webis, for the replay tests |
| `server.py` | The MCP server and its 12 tools |
| `agent.py` | LangGraph agent; bridge and guarded `answer()` from `common/tdaq_common` |
| `check_llm.py` | Asks the agent about random partitions and checks against raw Webis (curl); needs the Webis tunnel |
| `eval_agent.py` | 13 fixed shifter questions → Markdown transcript for review |
| `probe_llm.py` | One-off check of which gateway models do tool calling |
| `test_*.py` | Offline tests built from responses captured live on 2026-11-20 |

## Replay: recorded Webis replies (Stage 4, step 3)

IS changes every second, so questions about now are tested on recordings, like DAQ-2's archive
replay. Design and sources: `plan/stage4-step3-design.md`, `plan/references.md`.

```bash
WEBIS_REPLAY=bench/cassettes/running.json uv run python agent.py -q "Is mytest running?"
```

- Built on VCR.py; matched on method, path and query, so a recording replays through any
  Webis address or tunnel port.
- A request that is not in the recording, or a missing recording file, is
  `WebisError('not_recorded')`: tools answer `available: false` (`running: null`), never
  "not running", and never go to the network.
- Webis errors (no such partition) are recorded and replayed as the same error.
- Recordings hold no Webis address, port or request headers, and only the content type of
  the reply headers. They still hold hostnames and application names from IS, so
  `bench/cassettes/` is gitignored.
- DAQ-1 reads the time only through `clock.py`, which in a replay gives the recording time
  (from `<scene>.meta.json`), so a replay answers the same on any day (a test keeps it so).
- `agent.py` and the combined assistant forward `WEBIS_REPLAY` to the server they start.

Recording a scene (needs the Webis tunnel; hold the partition steady while it runs):

```bash
uv run python record.py --scene running --partition <our partition>
WEBIS_REPLAY=bench/cassettes/running.json uv run python agent.py -q "Is <our partition> running?"
```

- One burst: every DAQ-1 tool for the partition (and the beam from `initial`), then every IS
  server, its object list and up to 60 objects per server (`--max-objects`); objects left out
  are listed in the summary, and questions about them answer `not_recorded`.
- Check take: after 60 s (`--gap`) the scene is read again without recording; if the run
  state, fault flag, run number or the partition list changed, the recording is deleted.
- `bench/cassettes/<scene>.meta.json`: partition, time (UTC), burst seconds, tool calls,
  unavailable calls, objects left out, stable values, and how many hostname-like names the
  recording holds (counted, never listed).
- A scene is never recorded over by accident (`--force`), and recording refuses to run while
  `WEBIS_REPLAY` is set.

Checking a scene is faithful (right after recording, partition unchanged, tunnel open):

```bash
uv run python check_cassette.py --scene running            # every request vs live Webis
uv run python check_cassette.py --scene running --offline  # replay vs recording, no Webis
```

- Per request: **same**; **moved** (counters, rates, update times: normal for live data); or
  **differs**: another HTTP status or error, attributes added or removed, a listing that gained
  or lost names, or a changed scene value (`state`, `fault`, `run_number`, `run_type`,
  `badChildren`, `errorReasons`).
- Faithful only if nothing differs and Webis answered every request; exit code 1 otherwise.
  The report is written to `bench/cassettes/<scene>.check.json` (gitignored).
- `record.py` runs the offline check itself and notes it in the summary
  (`replay_serves_all`).

## Findings (2026-11-20, tdaq-14-00-00, testbed partition `mytest`)

- **Webis JSON format.** An object is an array `[name, type, "DD/MM/YY HH:MM:SS.us", {name,
  descr, type, range, value}, ...]`; errors are HTTP 404 with `{"error", "error_description"}`.
- **IS time strings are local time.** `LumiBlock.Time` (ns since epoch) = 10:45:40 UTC was
  shown by IS as `11:45:40`, i.e. UTC+1 (CET) on that date; an unset time appears as
  `1/1/70 01:00:00` (epoch 0 in CET). The Webis API spec (`doc/openapi.yaml`) confirms IS
  timestamps are "local time"; tools label them "local time of the Webis server".
- **Production check of the PDF example (browser, CERN SSO, 2026-11-20).**
  `https://atlasop.cern.ch/info/current?format=json` listed only `["initial"]`; the `ATLAS`
  partition was not up (`No such partition: ATLAS`), and the Run Status page fields were empty.
  Correct answer: "ATLAS is not running" — which DAQ-1 now gives for this case. Scripted access
  (`auth-get-sso-cookie` with Kerberos) was refused by CERN SSO ("Kerberos is not set up…"),
  so automated production access needs an approved path.
- **Production access path.** The Webis API spec lists `https://atlasop.cern.ch` as the
  "ATLAS production server" (and `rhauser-c9s.cern.ch` as a TBED test server). The real
  `ATLAS` partition is only reachable there; `WEBIS_URL` plus authentication would point the
  same tools at it. Needs supervisor approval. The spec's `attr=` and `regex=` query options
  would reduce load on production.
- **Model choice.** On the CERN AI Gateway, 5/6 chat models handled tool calling;
  `gpt-oss-20b` was fastest (~2 s) and most literal; `hf-qwen3-32b-awq` added an unsupported
  claim; `gemma-4-12b` is not available to sandbox keys.
- **Failure modes found and fixed:**
  1. *Misattributed timestamp* — the agent presented the IS publish time as the time of the
     START transition. Fixed in the tool (field semantics + explicit
     `last_transition_time: null`) rather than only in the prompt.
  2. *Malformed tool call from the gateway* — `list_partitions<|channel|>commentary` with
     args `{""}` (harmony-format leak, seen for a zero-argument tool) ended the run silently.
     Fixed: no zero-argument tools; `answer()` retries and never returns an empty reply.
  3. *Fluent answer with no tool call* — "Give me an overview of mytest" produced an invented
     partition list (incl. a non-existent "ATLAS") in 4/4 runs. Fixed in code: answers with
     no tool call are retried and, if it persists, prefixed `[Unverified: no IS data was queried]`.
  4. *Servers taken for applications* — fixed via tool description.
  5. *Invented alternatives* — after `invalid_partition`, the model listed made-up
     partitions ("ATLAS-01 (example)") even though it had called a tool. Fixed in the tool:
     the error now includes the real `existing_partitions` (3/3 runs correct afterwards).
  6. *History questions* — IS cannot say when a run last happened; tool descriptions and
     the prompt now say so and point to P-BEAST.
  7. *Interpreting states* — "INITIAL" was explained as "ready for a new run" (wrong: it
     still needs CONFIGURE and CONNECT). Prompt now forbids unrequested interpretation.
  9. *Context dilution in a long conversation* — asked as question 6 of 10 in one conversation,
     the PDF question got "not available" although the tool returned `running: false` (single
     questions were fine), and in another run the model only used `list_partitions`. Fixed in
     the tools: a leading `conclusion` sentence, and a `note` on `list_partitions` that an absent
     partition is not running. Afterwards 3/3 conversation runs answered "not running".
  8. *Environment not passed to the MCP server* — MCP's stdio launcher does not forward the
     parent's environment, so `WEBIS_URL` was ignored (a request meant for :8081 went to :8080).
     Fixed: `agent.server_transport()` passes it explicitly; `agent.py -w URL`.
- **`langchain-mcp-adapters`** requires `mcp<2` and cannot be used with FastMCP 4; a 15-line
  bridge in `agent.py` replaces it.
