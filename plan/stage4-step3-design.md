# Stage 4, step 3: recording current values (design)

Goal: questions about **now** must be testable like questions about the past. IS changes every
second, so a test needs a fixed copy of what IS said: record once from our own partition,
replay in every test run, and compute the answer keys from the same copy.

## 1. What others do (13 December 2026; full references in references.md)

| Approach | Layer recorded | Match key | On a request with no recording |
|---|---|---|---|
| VCR.py / pytest-recording (standard Python test tool) | HTTP requests of the client library | method, scheme, host, port, path, query (default) | mode `none`/`once`: error, never the network |
| StableToolBench (Guo et al. 2024, arXiv 2403.07714) | tool API responses (cache) | category, tool, API name, arguments | real API, then an **LLM invents** a reply, which is cached |
| AgentCheck (arXiv 2607.11098) | tool responses in the agent loop | tool, arguments, call index | later calls go live after the agent diverges |
| mcptape | MCP messages (proxy) | method + params (key order ignored) | JSON-RPC error; `--strict` fails the run |
| WebArena, τ-bench, AppWorld | the whole environment (own servers, fixed database) | — | answers graded from the environment's state |

Lessons:
1. Recording and replaying is the accepted way to make tool-using agents testable
   (StableToolBench was built because ToolBench results could not be reproduced months later).
2. A missing recording must be an **error**, not "no data" (VCR.py, mcptape). StableToolBench's
   LLM-simulated replies are not acceptable for us: they are invented telemetry.
3. Check replay fidelity, don't assume it (AgentCheck reruns cached scenarios; StableToolBench
   measures stability).
4. Control the environment (WebArena): our own partition, not production.
5. Grade from the recorded state (τ-bench): answer keys are computed from the recording.
6. Remove secrets at record time (mcptape).

## 2. Decision

**Use VCR.py at the HTTP layer of `daq1/webis.py`**, under `WEBIS_REPLAY=<dir>`.

Why this layer:
- Same layer as DAQ-2's replay (the P-BEAST client), so both halves are tested the same way and
  the tool code itself runs in every test (an MCP-level recording such as mcptape would skip it).
- VCR.py is the standard tool, already supports `httpx`, which `webis.py` uses. Checked on
  2026-12-13: it records `webis.list_partitions()`, replays it with the server down, and refuses
  an unrecorded request.
- Not StableToolBench's cache-plus-simulator: no invented values.

Settings:
- `match_on = method, path, query`: host and port are left out, so a recording replays whatever
  the tunnel port was, and no hostname is needed to match.
- record mode `once` when recording, `none` in tests.
- An unmatched request becomes `WebisError("not_recorded", ...)`, so tools answer
  `available: false, reason: not_recorded`, never "not running".

## 3. Scenes

One cassette per **scene**: our own partition held in one known state while every request the
tools can make is recorded in one short burst (all partitions, servers, the objects of the 12
tools). Planned scenes:

| Scene | Partition state | Tests |
|---|---|---|
| S1 running | RUNNING, triggers on | state, run number, rates, overview |
| S2 stopped | configured, not running (e.g. CONNECTED) | "is it running?" = no, with basis |
| S3 down | partition not up | `running=false` from "not in IS" |
| S4 fault | an application in error, if our partition allows it | fault, bad children |
| S5 Webis down | (no recording: tunnel closed) | `available: false`, never a guess |

Each scene is recorded twice, a minute apart; values that should not change between the two
(state, run number) are compared. A scene whose state changed while recording is discarded.

## 4. Answer keys and checks

- Answer keys are computed from the cassette, by code, as for DAQ-2 (`bench/questions.py`).
- Fidelity: right after recording, replay every request and compare with the live reply
  (the DAQ-1 version of `daq2/check_replay.py`).
- Privacy: cassettes are gitignored (they hold hostnames and application names); headers and
  the Webis host are removed at record time; the hostname/username grep runs before any commit.

## 5. Steps

1. **Done 2026-12-13.** `WEBIS_REPLAY` in `webis.py` with VCR.py (`daq1/cassette.py`); misses
   and a missing file as `not_recorded`; tests with a fake Webis (`daq1/fake_webis.py`,
   17 tests in `daq1/test_cassette.py`, 1 through the combined server). Header scrubbing is
   done at record time here already.
2. **Done 2026-12-13.** Recorder `daq1/record.py`: one scene, one burst (all tool calls, then
   every IS server and up to 60 objects each), a check take after 60 s that deletes the scene
   if the state, fault, run number or partition list changed, and a summary file (17 tests in
   `daq1/test_record.py`, on the fake Webis).
3. **Done 2026-12-13.** Fidelity check `daq1/check_cassette.py`: every recorded request vs live
   Webis (same / moved / differs; faithful only with no real difference and no gap), and
   `--offline`, replay vs recording, which `record.py` runs itself (16 tests in
   `daq1/test_check_cassette.py`).
4. **Recorded 2026-12-13** on our own partition (scenes in `daq1/bench/cassettes/`, local only):

   | Scene | Partition state | Tool calls | Check vs live | Replay vs recording |
   |---|---|---|---|---|
   | `stale-running` | IS says RUNNING, but the root controller had been gone since 23 Nov | 423 | faithful (334 requests) | 334/334 |
   | `down` | partition not in IS | 13 | faithful (22) | 22/22 |
   | `stopped` | CONNECTED after STOP | 403 | faithful (314) | 314/314 |
   | `running` | RUNNING, recorded after 5 min warm-up | 415 | faithful (326) | 326/326 |

   Lessons:
   - **Stale state.** On arrival the partition showed RUNNING in IS, but its root controller
     process had died about 20 days earlier; other applications kept publishing, so IS looked
     alive. DAQ-1 answers "running" for it (it returns the update time, but does not warn that
     it is old). Kept as scene `stale-running`: a test of whether the assistant is fooled by
     stale data.
   - **Clean restart.** `pmg_kill_partition` had no effect (the process manager had lost its
     registration); the leftover processes of our private partition and its private `initial`
     were ended directly, old IS backup files moved aside, and the partition started fresh.
   - **Warm-up.** A first `running` take one minute after START was not faithful: new histogram
     objects appeared during the check. After a 5 minute warm-up it was.
   - **Process manager self-tests.** Short-lived PMG self-test entries
     (`...:TestRCAppRunning:test_app_pmg`, `...:TestPMG:test_dummy`) came and went between
     recording and check. Rule added AFTER these first checks, by the user's decision: they are
     normal (listing or reading them); nothing else is ignored. `stopped` and `running` were
     then recorded and checked again; `stale-running` and `down` were faithful without it.
   - Rejected reads: 92 histogram objects have `/` in their names, which `webis.py` refuses by
     design (path safety); the replay gives the same refusal.

5. **"Now" questions, first run (2026-12-13, DAQ-1 agent, gpt-oss-20b, replay).**
   `daq1/now_bench.py`: 6 questions per scene (running, state, run number, fault, partitions,
   overview); keys computed by code from the raw IS replies; a root-controller state older than
   1 h at recording time is stale (chosen after seeing ages of 207 s and 220 s alive vs 19 days
   dead); judge fixed and tested before any answer. The question set names our partition, so it
   stays with the recordings (gitignored).

   | Scene | Right |
   |---|---|
   | running | 6/6 |
   | stopped | 6/6 |
   | down | 6/6 |
   | stale-running | **1/6** |
   | total | 19/24 |

   In `stale-running` the agent says "Yes, currently running" every time. In the overview it
   even reports "IS last update: 23 Nov" next to "currently RUNNING (no fault)": the age is in
   the tool reply, but nothing tells the model that a 19-day-old state cannot be trusted. Other
   objects of the partition (e.g. the luminosity block) were still updated that morning, so a
   staleness check must look at the root controller itself. This is the first measured failure
   of the "now" half, and a candidate fix for DAQ-1 (a `stale` flag from the root controller's
   update age, as the meaning layer did for the archive).

6. **Stale warning, second run (2026-12-13, same questions, same judge, same model).**
   DAQ-1 now reads the time only through `clock.py` (the recording time in a replay). If the
   root controller's IS update is older than 1 h, `get_run_state`, `get_partition_overview` and
   `list_partitions` return `stale: true`, `running: null` and a conclusion that starts with
   "Unknown whether ... is running", and the prompt tells the agent never to call a stale state
   current.

   | Scene | First run | Second run |
   |---|---|---|
   | running | 6/6 | 6/6 |
   | stopped | 6/6 | 6/6 |
   | down | 6/6 | 6/6 |
   | stale-running | 1/6 | **5/6** |
   | total | 19/24 | **23/24** |

   The one miss: "What run number is it on at the moment?" The agent called only
   `get_run_info`, which reads the run parameters and has no stale check, and answered the old
   run number as current. The judge was not changed. The fix is to give `get_run_info` (and any
   other tool that answers "now" from the root controller's data) the same stale check.
7. Rerun the routing bench with live recordings (the 9 "extra" calls should disappear).

## 6. Open question for the supervisor

Questions that compare now with the past need **the same system** in both halves, but our own
partition is not archived in P-BEAST. For those questions, should the "past" half use ATLAS
recordings (routing test only), or can a partition we run be archived in P-BEAST for a short
time?
