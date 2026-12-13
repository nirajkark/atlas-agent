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
4. With the tunnel: record S1–S4, check fidelity, write the "now" questions and their keys.
5. Rerun the routing bench with live recordings (the 9 "extra" calls should disappear).

## 6. Open question for the supervisor

Questions that compare now with the past need **the same system** in both halves, but our own
partition is not archived in P-BEAST. For those questions, should the "past" half use ATLAS
recordings (routing test only), or can a partition we run be archived in P-BEAST for a short
time?
