# DAQ-2: MCP server for archived ATLAS TDAQ data (P-BEAST)

Read-only FastMCP server answering questions about the **past**, e.g. "Was the partition
running around 08:00 CERN local time on 20 October 2025?"

```
question -> agent.py (LLM) -MCP/stdio-> server.py (28 tools) -> pbeast.py -HTTPS-> P-BEAST
                                           timeutil.py  series.py  catalog.py
```

## Status (2026-12-01)

- Works against the real P-BEAST (eduVPN, no login needed); all catalogue names confirmed.
- Reference question on real data: ATLAS was in state NONE at 08:00 and entered RUNNING at
  08:16:28.511 CEST on 2025-10-20. The project example says 08:16:30; the 2 s difference is
  not explained.
- Evaluation with gpt-oss-20b: see `evals/` (the file marked SIMULATED uses invented data).
  Last run (2 December 2026): 13 questions on 20 October 2025 after the fixes; 12 October
  2025 was run before them.
- Known weakness: asked WHY a run stopped, gpt-oss-20b may write "because the state changed",
  although it also says that the archive does not record the reason.
- Known weakness: "Was ATLAS taking data?" is answered from the Run Control state alone. On
  2 June 2025 ATLAS stayed RUNNING with no triggers and the agent answered "yes" twice
  (`evals/20261210-june2-running-without-triggers.md`).
- The archive this client reads is not live: on 2026-12-10 its newest data was from
  2026-12-03 09:51 UTC, and new data seemed to arrive about once a week.

## Rules

1. **Missing data is never "not running".** Unknown is `running: null` with a reason.
2. **Every time has a zone.** Input without one is refused; hours skipped or repeated by the
   clock change are refused; output gives CERN local time (CET/CEST) and UTC.
3. **No massive queries.** Windows are at most 2 h, enforced before any request.
4. **Exact series.** Raw data is requested and regular expressions are off, except three fixed
   patterns of our own: the run controllers of one partition (`get_controllers_at`, refused
   above 100 controllers), the storage streams (`get_stream_rates_at`) and the ROS objects
   `DF.ROS.*` (`get_ros_at`: about 96 ROSes and 176 readout modules for ATLAS, a 2-minute
   window only, user filters applied after the reply, never put into the pattern).
5. **Traceable.** Replies name the series, the window and the endpoint.
   A date without a time, an offset contradicting the zone, and CET/CEST out of season are
   refused too.
6. **Read-only.**
7. **No left-over run values.** Run number, type and recording are withheld when the state
   shows that no run was active.

## How archived values are read

| Archive content | Interpretation |
|---|---|
| two points with the same value | the value was held between them |
| `null` point (end of validity) | unknown from then on |
| last value older than 5 min | unknown (run type and recording: 2 h) |
| first point in the window | not a transition: what came before is unknown |
| no points | unknown |

The 5 minute limit is a choice based on the ~10 s republishing seen in DAQ-1.

## P-BEAST REST facts (from `bin/server_web.cpp`, not from memory)

- Series id: `partition.class.attribute.object`, with the IS **class** (`RCStateInfo`), not
  the IS server (`RunCtrl`).
- `from`/`to`, `prevInterval`/`nextInterval` are **seconds**; reply points are **milliseconds**.
- `isRegexp` defaults to true; name listings are cut at 64 and series downsampled at 100
  points by default, silently.
- Downsampled replies cannot be used for transitions: with `sampleInterval` 5-30 s the first
  RUNNING point came 45 min to 12 h late (checked 2026-12-01). Raw data is always requested.
- Errors are HTML pages; "no data" is HTTP 200 with `[]`.

## Use

```bash
uv sync && uv run pytest
uv run python probe.py                         # access + does the catalogue match?
uv run python agent.py -v -q "Was ATLAS running around 08:00 CERN time on 20 October 2025?"
uv run python ui.py                            # web page on http://127.0.0.1:8765
uv run python eval_agent.py                    # fixed questions, for human review
uv run python check_llm.py -n 6 -s 1           # random times, checked against plain curl
```

The web page listens on this computer only, shows the tool calls and raw results under every
answer, and never receives the LLM key. Do not put it on a network: it has no login.

The public CERN CA chain is in `certs/` and used by this client only (certificate checking is
never switched off; `PBEAST_CA_BUNDLE` replaces the file). `PBEAST_URL` selects another server. The LLM
key is read from `AIGW_API_KEY`, `daq2/.env` or `daq1/.env`.

Demo without network: `uv run python sim_pbeast.py`, then
`PBEAST_URL=http://127.0.0.1:8090` and partition `SIM_ATLAS` (invented data).

## Service partitions: initial, initialL1CT, OLC (2026-12-10)

- The top controller of `initial` is `RunCtrl.DefaultRootController`, not `RootController`
  (`catalog.ROOT_CONTROLLER`). All three partitions were RUNNING for days around
  2025-10-20: RUNNING there means their services run, not that ATLAS takes data.
- LHC values are archived in `initial`, fill number and luminosity in `OLC`
  (`catalog.CONDITIONS`). `get_lhc_at` reads them at a time; `get_known_series` over a period,
  always from their own partition. The archive gives no units; the luminosity unit is not
  stated, the beam-energy unit (GeV) is inferred.
- `get_controllers_at` lists every run controller of a partition with state and fault. It
  refuses partitions with more than 100 controllers (ATLAS) instead of a massive query.
- No trigger rates were found in `initialL1CT` around 2025-10-20 09:50. The central trigger
  rates are archived in partition ATLAS instead (`CtpcoreTriggerRateInfo`, object
  `L1CT.CTPCORE.Instantaneous.TriggerRates`; not used by the tools yet).
- A reply saying the archive does not contain something is sent back once and, if repeated,
  marked: a failed search only shows that the tools did not find it.
- A gateway error (malformed model reply) is retried with a changed request; the same request
  failed the same way at temperature 0.

## Meaning layer (Stage 3, 2026-12-11 and 12)

Tools that apply an agreed rule, so the model does not have to guess what a word means.
`TDAQ_MEANING=off` removes them (and their prompt lines) to measure what they add.

| Tool | Rule |
|---|---|
| `get_taking_data_at`, `get_taking_data_periods` | taking data = Run Control RUNNING and L1 rate above 0 (confirmed by the supervisor) |
| `get_problem_at`, `get_problem_periods` | problem = the top controller's fault flag, with error reasons and bad children; a stopped state is not a problem |
| `get_stable_beams_at`, `get_stable_beams_periods` | stable beams = LHC beam mode STABLE BEAMS; the flag only as a fallback, with warnings |
| `get_rate_anomalies` | zero L1 rate while RUNNING, and dips below 10 % of the median rate while RUNNING; rule and threshold in every reply |
| `get_incident_timeline` | what happened, in time order (`timeline.py`): state changes with time spent in each, fault flag, error reasons (at most 10 per change), rate drops, new runs, beam mode, recorded stop reasons; the longest stop step; never causes |

Always on (a fact about the archive, not a rule): `get_data_freshness` finds the newest
archived time, and every tool adds `reason: not_archived_yet` with `archive_newest` to a
no-data reply about a recent time after it.

Check the rule tools alone against the answer key: `uv run python bench/tool_vs_key.py`.

## Shared code (Stage 2, 2026-12-11)

The answer loop (`agent.answer`), tool bridge, key loading, tool registration (`server.tool`),
time format and root-controller table now come from `common/tdaq_common`, the same code as
DAQ-1 (see `common/README.md`). New: a grounding mark under answers with a number or time
that no tool returned, a step limit of 12 tool calls, long text cut at 600 characters,
optional traces (`TDAQ_TRACE`) and call logs (`TDAQ_SERVER_LOG`).

## Open points

- Two equal values with a silent gap between them are read as held throughout. For the state
  this is checked when it is RUNNING (published about every 20 s): more than 5 minutes of
  silence is unknown. An idle controller may be silent for hours (ATLAS on 2025-10-20
  published NONE at 01:45:15 and next at 08:09:14), so an idle state rests on the
  publications before and after. `get_run_at` and other series are not checked.
- Grafana "Basic Dashboard for ATLAS" (18 panels): 17 are readable by name or with a
  dedicated tool (including all 3 ROS Information panels via `get_ros_at`); storage
  bandwidth is readable only as the Global total, not per stream. Series names were
  compared, not plots.
- Run type and recording are unknown when set more than 2 h before the requested time.
