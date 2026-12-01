# DAQ-2: MCP server for archived ATLAS TDAQ data (P-BEAST)

Read-only FastMCP server answering questions about the **past**, e.g. "Was the partition
running around 08:00 CERN local time on 20 October 2025?"

```
question -> agent.py (LLM) -MCP/stdio-> server.py (13 tools) -> pbeast.py -HTTPS-> P-BEAST
                                           timeutil.py  series.py  catalog.py
```

## Status (2026-12-01)

- Code and offline tests: done.
- All tools exercised over MCP stdio and HTTP against `sim_pbeast.py`, which serves
  **invented** data.
- **Not yet done:** any query to the real P-BEAST, and any run with an LLM (no CERN network
  access when this was written). `probe.py` and `eval_agent.py` are ready for that.

## Rules

1. **Missing data is never "not running".** Unknown is `running: null` with a reason.
2. **Every time has a zone.** Input without one is refused; hours skipped or repeated by the
   clock change are refused; output gives CERN local time (CET/CEST) and UTC.
3. **No massive queries.** Windows are at most 2 h, enforced before any request.
4. **Exact series.** Regular expressions are off and raw data is requested.
5. **Traceable.** Replies name the series, the window and the endpoint.
6. **Read-only.**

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
- Errors are HTML pages; "no data" is HTTP 200 with `[]`.

## Use

```bash
uv sync && uv run pytest
uv run python probe.py                         # access + does the catalogue match?
uv run python agent.py -v -q "Was ATLAS running around 08:00 CERN time on 20 October 2025?"
uv run python eval_agent.py
```

`PBEAST_CA_BUNDLE=/path/to/cern-ca.pem` is needed where the CERN CA is not trusted
(certificate checking is never switched off). `PBEAST_URL` selects another server. The LLM
key is read from `AIGW_API_KEY`, `daq2/.env` or `daq1/.env`.

Demo without network: `uv run python sim_pbeast.py`, then
`PBEAST_URL=http://127.0.0.1:8090` and partition `SIM_ATLAS` (invented data).

## Open points

- Series names in `catalog.py` come from IS, not from P-BEAST; confirm with `probe.py`.
- The Grafana "Basic dashboard" has not been compared with the catalogue yet.
- Whether the API needs a login is unknown; a login redirect is reported as `auth_required`.
- Run type and recording are unknown when set more than 2 h before the requested time.
