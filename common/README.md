# tdaq-common: code shared by DAQ-1 and DAQ-2

Both assistants (`daq1/`, current values from IS; `daq2/`, past values from P-BEAST) depend on
this package (`uv` path dependency, editable). Tests: `cd daq2 && uv run pytest ../common/tests`.

| module | what it does |
|---|---|
| `bridge.py` | exposes every MCP tool as a LangChain tool; optional `record` hook per call |
| `keys.py` | AI Gateway key from the environment or the first `.env` that has it (never printed) |
| `checks.py` | the answer loop: retries gateway errors, malformed calls, answers without tools, "not in the archive" claims and causes; step limit (12 tool calls); grounding mark |
| `grounding.py` | every number and clock time in an answer must appear in a tool result or the question; rounding and unit prefixes allowed; a time with a zone must have that zone in the source |
| `servers.py` | `read_only_tool`: read-only annotation, errors as `available=false`, long text cut (600 characters, 200 items), one log line per call if `TDAQ_SERVER_LOG` is set |
| `tdaq.py` | TDAQ facts shared by both (root controller per partition, service partitions) and the time format `{cern_local, utc}` |
| `provenance.py` | typed shared fields of a tool result: `available`, `reason`, `detail`, `time`, `basis`, `source`, `series`, `unknowns` |
| `trace.py` | one JSON line per question (calls, checks fired, ungrounded values) if `TDAQ_TRACE` is set |

Switches: `TDAQ_GROUNDING=off` disables the grounding mark (for comparisons).

**Grounding mark.** A flagged answer is kept and gets a last line
`[Check: not found in the tool results, verify before use: ...]`. On the Stage 1 baseline it
flagged 6 of 95 answers that used tools, all real errors (CET written for a CEST date; a CEST
time labelled UTC), and no correct value.
