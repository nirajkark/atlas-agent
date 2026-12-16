# DAQ-2 — Archived Information Service (P-BEAST)

Standalone read-only MCP server (`server.py`) and CLI agent (`agent.py`) for querying **archived** ATLAS TDAQ data from P-BEAST.

- **Scope:** Strictly factual archived queries (no unverified meaning-layer heuristics or invented thresholds).
- **Validation:**
  - Case-insensitive validation of `partition` and `is_class` against live P-BEAST listings (`atlas` -> `ATLAS`), refusing empty or placeholder arguments.
  - No silent `partition="ATLAS"` default — missing partitions prompt the user.
  - Strict ISO-8601 timestamp and timezone checking (`timeutil.py`); never guesses a timezone.
- **State transitions (`get_state_transitions`):** Supports both explicit time intervals (`start` + `end`, max 2h) and the last `N` transitions (`last_n`, within an interval or searching backwards from `end` / newest archive time).
- **Tools:** `pbeast_health`, `get_data_freshness`, `list_partitions`, `list_classes`, `list_attributes`, `list_objects`, `list_known_series`, `get_series`, `get_known_series`, `get_state_at`, `get_state_transitions`, `get_rc_commands`, `get_state_durations`, `get_run_at`, `get_controllers_at`, `get_counter_change`, `get_rates_at`, `get_rate_statistics`, `get_stream_rates_at`, `get_lhc_at`.

## Usage

```bash
# Interactive (history ON by default; -v prints LLM request timestamps + full P-BEAST queries)
uv run python agent.py -v

# Single question
uv run python agent.py -v -q "Give me the last 10 transitions of the root controller for atlas between 22:30 and 23:30 CERN time on 11 July 2025."

# Disable conversation history for reproducibility tests
uv run python agent.py --no-history -v -m <gateway-model>
```

## Offline Tests

```bash
uv run pytest tests
```
