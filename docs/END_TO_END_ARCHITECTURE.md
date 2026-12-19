# ATLAS TDAQ AI Agent Platform — End-to-End Architecture Specification

| Field | Value |
|---|---|
| **Baseline Codebase** | Branch `testing` @ commit `a47a8fd` (`88` offline tests, `10` `daq1` tools, `18` `daq2` tools) |
| **Status** | Target Production End-to-End Specification (Documentation Only — Phases 1–2 Implemented Next; Phase 3 Trigger-Gated) |
| **Companion Docs** | [Current State (`testing`)](ARCHITECTURE.md) · [Production Blueprint & Migration Map](PRODUCTION_ARCHITECTURE.md) · [ADRs](adr/README.md) · [Adding a Service](ADDING_A_SERVICE.md) · [Benchmarking](BENCHMARKING.md) |

> **Scope note:** This document specifies the complete end-to-end mechanics — trust boundaries, contracts, 10-stage request execution pipeline, retry & freshness state transitions, typed Grounding v2 algorithm, multi-turn clarification flows, observability, evaluation data flow, and Phase 3 multi-service scaling — so every component can be implemented and verified unambiguously. Where a mechanism differs from branch `testing` (`a47a8fd`), the baseline state is called out explicitly.

---

## 1. End-to-End Deployment Topology & Trust Boundaries

Every secret, certificate, and network hop stays inside an explicit trust zone. Even when a Web UI is added in Phase 3, the browser **never** holds credentials and **never** contacts MCP servers, Webis, P-BEAST, or the CERN AI Gateway directly.

```mermaid
flowchart LR
    subgraph Z1["Trust Zone 1: Operator Client"]
        CLI["Terminal / SSH Session (Now)\nCLI REPL (--history, -v)"]
        BROWSER["Browser Web UI (Phase 3)\nHTTPS + SSE only · Zero secrets"]
    end

    subgraph Z2["Trust Zone 2: Agent Host / Gateway (tdaq-runtime [agent])"]
        HOST["CLI Runner (Now) / FastAPI + CERN OIDC (Phase 3)\nHolds AIGW_API_KEY · Rolling History / SessionStore\nInput Gates · Freshness Guard · Grounding v2 · Trace"]
        BRIDGE["MCP Client Bridge\nstdio subprocess (Now/CI) or\nInternal TLS Streamable HTTP (Staging/Prod)"]
    end

    subgraph Z3["Trust Zone 3: Stateless MCP Servers (Zero LLM Deps)"]
        S_LIVE["is_live (tdaq_is_live)\nTier 3 · Webis HTTP GET"]
        S_ARCH["is_archive (tdaq_is_archive)\nTier 2 · P-BEAST HTTPS GET + cern-ca.pem"]
        S_FUT["Future: pmg / config_oks / ers\nTiers 1-3 · Zero shared state"]
    end

    subgraph Z4["Trust Zone 4: CERN Internal Backends & Inference"]
        AIGW["CERN AI Gateway\nhttps://aigw.cern.ch/\ngpt-oss-20b · qwen3.8-27b-fp16"]
        WEBIS["Webis REST (HTTP GET)\nLive IS (future OKS/ERS)"]
        PBEAST["P-BEAST REST (HTTPS GET)\nArchived IS Time Series"]
        BACK_FUT["Future: OKS · Splunk · MTS"]
    end

    CLI --> HOST
    BROWSER -.->|"HTTPS + SSE (CERN SSO)"| HOST
    HOST <-->|"HTTPS (AIGW_API_KEY)"| AIGW
    HOST --> BRIDGE
    BRIDGE -->|"MCP JSON-RPC"| S_LIVE & S_ARCH
    BRIDGE -.->|"MCP Streamable HTTP"| S_FUT
    S_LIVE -->|"HTTP GET (?format=json, no redirects)"| WEBIS
    S_ARCH -->|"HTTPS GET (CERN CA, no redirects)"| PBEAST
    S_FUT -.-> BACK_FUT
```

### Trust-Boundary Invariants

| Boundary | Hard Invariant |
|---|---|
| **Zone 1 → Zone 2** | Untrusted operator text (including accidental terminal/table pastes and adversarial prompts). Never trusted for URL construction or tool bypass. |
| **Zone 2 → Zone 3** | MCP JSON-RPC only. `AIGW_API_KEY` is **never** passed into MCP server subprocess environments; `server_transport()` forwards only explicit allowlisted backend env vars (`WEBIS_URL`, `WEBIS_TZ`, `WEBIS_TIMEOUT`, `PBEAST_URL`, `PBEAST_CA_BUNDLE`, `TDAQ_SERVER_LOG`). |
| **Zone 3 → Zone 4** | Strictly HTTP/HTTPS `GET` with `follow_redirects=False` (prevents SSRF and prevents CERN SSO HTML login pages from being followed silently). URL userinfo (`user:pass@`) is redacted before logging or errors. |
| **Zone 4 → Zone 2** | Untrusted external telemetry strings (e.g., IS `errorReasons`, HTML `<br>` tags, control characters) are stripped by `sanitize_text()`, capped to 64 KB per tool reply, and verified post-generation by Grounding v2. |

---

## 2. Shared Contract Layer (`packages/tdaq-contracts`)

`tdaq-contracts` has **zero I/O, zero `fastmcp`, and zero LLM dependencies** (only `pydantic` and `tzdata`). Every MCP server, agent runtime, future orchestrator, Web API, and offline eval shares these exact contracts.

### 2.1 Four-Value Effect Taxonomy (`tdaq_contracts/effects.py`, [ADR-005](adr/ADR-005-four-value-effect-taxonomy.md))

```python
class EffectClass(str, Enum):
    READ = "read"               # Bounded single-object or metadata lookup
    READ_HEAVY = "read-heavy"   # Multi-object fan-out or archive scan (must enforce caps + caveats)
    SUBSCRIBE = "subscribe"     # Stateful live stream (SSE / MTS / PMG link_client) -> REFUSED
    MUTATE = "mutate"           # Changes TDAQ or OS process state -> REFUSED

ALLOWED_READ_ONLY_EFFECTS = frozenset({EffectClass.READ, EffectClass.READ_HEAVY})
```

Registration of any tool with `effect not in ALLOWED_READ_ONLY_EFFECTS` raises `ValueError` at server startup. Every registered tool automatically receives MCP annotations `{"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}`.

### 2.2 WP2 Semantic Vocabulary Registry (`tdaq_contracts/vocabularies.py`, [ADR-004](adr/ADR-004-vocabulary-registry-and-collision-test.md))

```python
class VocabularyId(str, Enum):
    RC_FSM = "rc.fsm"                   # RCStateInfo.state (11 states)
    RC_SUPERVISION = "rc.supervision"   # DAQApplicationInfo.status (7 states)
    PMG_PROCESS = "pmg.process"         # PMGPublishedProcessData.state (9 states)
    ERS_ISSUE = "ers.issue"             # ERS issue severities & msgIDs
    IS_GENERIC = "is.generic"           # Non-RC Information Service objects
    OKS_CONFIG = "oks.config"           # Static OKS configuration resources

class StateToken(BaseModel, frozen=True):
    vocabulary: VocabularyId
    name: str
    display: str
    code: int | None = None
    meaning: str
```

Because `StateToken` is frozen and includes `vocabulary`, `StateToken(vocabulary=RC_FSM, name="RUNNING", ...)` and `StateToken(vocabulary=PMG_PROCESS, name="RUNNING", ...)` can **never** compare equal. `packages/tdaq-contracts/tests/test_collision.py` verifies all six WP1 colliding tokens (`RUNNING`, `ABSENT`, `NOTAV`, `REQUESTED`, `EXITED`, `FAILED`) carry distinct, non-empty `meaning` strings and fails CI if a new service introduces an undeclared collision.

### 2.3 Uniform Provenance Envelope (`tdaq_contracts/provenance.py`)

```python
class Instant(BaseModel):
    cern_local: str    # "YYYY-MM-DD HH:MM:SS CET|CEST"
    utc: str           # "YYYY-MM-DD HH:MM:SS UTC"

class Caveat(BaseModel):
    kind: str          # e.g. "incomplete_scan", "archive_downsampled", "ers_throttling"
    why: str           # Factual explanation of the bound/limitation

class UnansweredItem(BaseModel):
    question: str      # e.g. "command_sender", "process_liveness", "stack_trace"
    why: str           # Exact reason + authoritative service to query

class ProvenanceEnvelope(BaseModel):
    model_config = ConfigDict(extra="allow")   # Preserves tool-specific payload fields

    schema_version: str = "1.0"
    available: bool                            # False ALWAYS means no value/error; NEVER "not running"
    tier: Literal[1, 2, 3] | None = None       # 1=Config(OKS), 2=Archive(P-BEAST/Splunk), 3=Live(Webis)
    vocabulary: VocabularyId | None = None
    reason: str | None = None                  # Machine-readable error/abstention code
    detail: str | None = None                  # Human explanation (stripped from Grounding v2 numbers)
    time: Instant | None = None
    basis: str | None = None                   # How an archive point was determined
    source: str | list[str] | None = None      # Exact Webis URL(s) or P-BEAST endpoint/series
    series: str | list[str] | dict | None = None
    caveats: list[Caveat] = Field(default_factory=list)
    not_answered: list[UnansweredItem] = Field(default_factory=list)
    unknowns: list[str] | None = None
```

#### Concrete Wire-Payload Examples Across Outcomes

| Scenario | Key Envelope Fields Returned by MCP Server |
|---|---|
| **Live RC state (`is_live`)** | `available=True`, `tier=3`, `vocabulary="rc.fsm"`, `partition="ATLAS"`, `state="RUNNING"`, `mode="Physics"`, `transition_time=2177`, `transition_time_unit="ms"`, `transition_time_seconds=2.177`, `not_answered=[{"question": "command_sender", "why": "..."}]` |
| **Typo (`is_live`, `"ATLASs"`)** | `available=False`, `tier=3`, `reason="possible_typo"`, `requested="ATLASs"`, `suggestions=["ATLAS"]`, `available_partitions=["ATLAS", "initial", ...]` ([ADR-002](adr/ADR-002-strict-unknown-partitions.md)) |
| **Absent partition (`is_live`)** | `available=False`, `tier=3`, `reason="partition_not_in_is"`, `requested="MyTestPart"`, `available_partitions=["ATLAS", "initial", ...]` (never `"not running"`) |
| **Truncated scan (`is_live`, `>100` ctls)** | `available=True`, `tier=3`, `vocabulary="rc.fsm"`, `complete=False`, `faulted_count=None`, `faulted_in_checked=2`, `caveats=[{"kind": "incomplete_scan", "why": "Only 100 of 240 controllers read; counts are partial"}]` |
| **Archived state (`is_archive`)** | `available=True`, `tier=2`, `vocabulary="rc.fsm"`, `time={"cern_local": "...", "utc": "..."}`, `state="CONNECTED"`, `running=False`, `basis="same value archived before and after"`, `published_before`, `published_after`, `summary="..."` |
| **Future ERS summary (`ers`)** | `available=True`, `tier=2`, `vocabulary="ers.issue"`, `caveats=[{"kind": "ers_throttling", "why": "counts are lower bounds"}, {"kind": "no_debug", "why": "..."}, {"kind": "ingestion_filter", "why": "..."}]`, `not_answered=[{"question": "stack_trace", "why": "local-only"}]` |

---

## 3. End-to-End 10-Stage Request Lifecycle

Every user turn executes through ten deterministic stages, cleanly split between host-side runtime (`tdaq-runtime [agent]`) and server-side execution (`services/*` + `tdaq-runtime/core`):

```mermaid
flowchart TD
    S0["Stage 1: Input Acquisition (agent/cli.py)\nTTY paste drain · Slash cmds (/history, /reset, /exit)"]
    S1["Stage 2: Pre-LLM Input Gates (guardrails/input_gates.py)\nis_pasted_table? · is_archive bare clock time w/o TZ?"]
    S1_OUT["Immediate Deterministic Clarification (0 LLM calls)\nSave exchange to history -> Return"]
    S2["Stage 3: History Assembly (agent/cli.py + agent/loop.py)\nPrepend bounded prior turns (<=6) · turn_start = len(prior)\nAttach is_archive prior-turn tool buffer (never is_live)"]
    S3["Stage 4: LLM Call & Gateway Retries (agent/loop.py)\nCERN AI Gateway (temp=0, seed=0, UTC+CERN log)\n5xx preserves prior · malformed pops paired tool_calls"]
    S4{"Tool Call Requested?"}
    S5["Stage 5: MCP Client Bridge (agent/bridge.py)\nstdio / HTTP · optional <svc>__ prefix\nStrip _debug_queries & print in -v · Trace.record"]
    S6["Stage 6: Server Core & Validation (core/tooling.py + validation/normalization)\nEffectClass check · Placeholder/possessive/typo check\nparallel_map query buffer · 64KB cap · Audit log"]
    S7["Stage 7: Read-Only Backend Client (webis.py / pbeast.py)\nHTTP/HTTPS GET · follow_redirects=False · CERN CA\nStrict URL/series hygiene · timeutil & series math"]
    S8["Stage 8: Freshness & No-Tool Check (guardrails/freshness.py)\nNo tool called + matches expanded _TELEMETRY_CLAIM?\n-> 1x retry with no_tool_hint, else [Unverified]"]
    S9["Stage 9: Typed Grounding v2 (guardrails/grounding.py)\nVerify exact IDs, bounded numbers, dates/times+zones,\nstates & booleans against tool JSON -> [Check: ...] if mismatch"]
    S10["Stage 10: History Commit & Output (agent/cli.py + trace.py)\nDrop [No answer]/[Unverified]/[Check:] from history\nStamp is_live replies [Live snapshot @ HH:MM] · Write Trace JSONL"]

    S0 --> S1
    S1 -->|"Gate triggered"| S1_OUT
    S1 -->|"Pass"| S2 --> S3 --> S4
    S4 -->|"Yes"| S5 --> S6 --> S7 --> S3
    S4 -->|"No (final text)"| S8
    S8 -->|"Tool was used"| S9 --> S10
    S8 -->|"No tool + non-telemetry"| S10
    S8 -->|"No tool + telemetry claim"| S3
```

### Detailed Stage Specifications

#### Stage 1 — Input Acquisition (`tdaq_runtime/agent/cli.py`)
- Isolates `import readline` and `read_terminal_input()` strictly inside `agent/cli.py` (fixing the `testing` bug where `common/tdaq_common/validation.py` L18–22 loaded `readline` inside MCP server subprocesses).
- Coalesces multi-line terminal pastes via `select` + `os.read` (`paste_drain_s=0.05`) so pasting a 20-line table becomes one message instead of 20 prompts.
- Handles REPL commands locally: `/exit`, `/reset` (clears both dialogue history and archive tool buffer), and `/history on|off` (runtime toggle alongside `--history`, `--no-history`, and `TDAQ_HISTORY`).

#### Stage 2 — Pre-LLM Input Gates (`tdaq_runtime/guardrails/input_gates.py`, [ADR-006](adr/ADR-006-structural-guardrails-no-intent-regex.md))
- **Gate A (`is_pasted_table`):** Catches single/multi-line Markdown tables (`| ... | ... |`), pasted `[llm]`/`[tool]`/`[webis]`/`[pbeast]` transcripts, or multiple `> ` prompts without a real question line. Returns immediate clarification (`0` LLM calls).
- **Gate B (`is_archive` missing-timezone pre-check):** Triggered only when a user message contains a clock time (`\b\d{1,2}[:.]\d{2}\b` or `\b\d{1,2}\s*(?:am|pm)\b`) AND **zero** timezone tokens (`UTC`, `GMT`, `CET`, `CEST`, `CERN`, `Geneva`, `Zurich`, `Europe/`, `Z`, `[+-]\d{2}:?\d{2}`) appear in the current message OR the last 2 turns of `history`.
  - Returns: `"Please specify whether that time is in CERN local time (Europe/Zurich) or UTC."`
  - **Crucial detail:** This clarification Q&A **is saved to `history`**, so when the user replies `"CERN time"` on Turn 2, Stage 2 passes `"CERN time"` through (no bare clock time) and the LLM receives Turn 1 + the timezone question + `"CERN time"`, immediately calling `get_state_at(..., timezone="CERN")`.
- **Explicitly absent:** No control-verb, greeting, or tool-meta regex gates (preserving commits `1cec23d` and `0ee96a2`).

#### Stage 3 — History Assembly & Scoping (`agent/cli.py` + `agent/loop.py`)
- Maintains a bounded `history: list[dict]` (`MAX_HISTORY_TURNS = 6` → at most 12 messages) and records `turn_start = len(prior)`.
- When `history=off` (`--no-history` or single `-q` invocation), `prior = []`, `turn_start = 0`, and prior tool buffers are empty — guaranteeing 100% single-turn reproducibility for benchmarks.
- For `is_live` (`tier=3`, mutable live data), every saved assistant message in `history` is tagged `[Live snapshot at HH:MM:SS TZ — call a tool to re-check current status]` so the 20B model knows prior states are stale.
- For `is_archive` (`tier=2`, immutable historical data), `cli.py` keeps a 6-turn ring buffer of raw tool JSON dicts passed into Grounding v2 so follow-up turns summarizing Turn-1 archived facts never trigger false `[Check: ...]` warnings.

#### Stage 4 — LLM Execution & Gateway Error Recovery (`tdaq_runtime/agent/loop.py`)
- Calls CERN AI Gateway (`ChatOpenAI`, `base_url="https://aigw.cern.ch/"`, `temperature=0`, `seed=0`, `timeout=120`, `max_retries=1`) with LangGraph `recursion_limit = 2 * MAX_STEPS + 1` (`25`).
- `VerboseLLMCallback` logs `[llm] <ISO-UTC> (<CERN-local>) request -> model=<model>` on every gateway call for CERN AI Gateway log correlation.
- **Exact failure handling (fixing all verified `testing` bugs):**

| Failure Condition | Handling in `agent/loop.py` | Saved to History? |
|---|---|---|
| `openai.APITimeoutError` | Return `[No answer: the LLM gateway timed out; ...]` immediately | No |
| `openai.APIConnectionError` | Return `[No answer: cannot reach the LLM gateway; check the VPN.]` | No |
| `GraphRecursionError` | Return `[No answer: the step limit (12 tool calls) was reached...]` | No |
| `openai.InternalServerError` (5xx) | Rebuild `messages = [*prior, {"role": "user", "content": note}]` and retry (up to `max_retries`). **Preserves `prior` AND keeps `turn_msgs = msgs[len(prior):]` aligned** (fixes the `testing` history-wipe + slice-offset bug). | Only if retry succeeds cleanly |
| `invalid_tool_calls` or empty reply | `_retry_messages()` pops trailing `ToolMessage`s **and** pops the preceding `AIMessage` if `tool_calls` is non-empty (fixes OpenAI HTTP 400 orphan-tool-call bug), appends system note, retries. | Only if retry succeeds cleanly |
| Telemetry claim with 0 tool calls | 1x retry with `policy.no_tool_hint`; if still 0 tools, return `[Unverified: no <source> data was queried]\n<text>`. | **No** (excluded from history) |

#### Stage 5 — MCP Client Bridge & Dual Transport (`tdaq_runtime/agent/bridge.py`)
- Connects to each MCP server via `fastmcp.Client`:
  - **Local CLI & offline CI:** `PythonStdioTransport` spawning `python -m tdaq_<svc>.server --transport stdio` with only explicit allowlisted backend env vars.
  - **Shared staging & future Phase 3 gateway:** Streamable HTTP (`--transport http --host 127.0.0.1 --port <N>`) over internal TLS with `X-Trace-Id` propagation.
- Wraps each MCP tool as a LangChain `StructuredTool` (optionally prefixed `<service_id>__<tool_name>` when a multi-service host mounts >1 server).
- Pops `_debug_queries` from `structured_content` before serializing JSON for the LLM so raw URLs never bloat the prompt or leak into grounding, prints `[tool]` + `[webis]`/`[pbeast]` GET URLs + elapsed seconds in `-v`, and calls `trace.record(tool_name, args, data)`.

#### Stage 6 — Server Core, Tool Wrapper & Normalization (`tdaq_runtime/core/`)
Every MCP tool executes inside `@read_only_tool(mcp, ServiceError, error_as_dict, effect=...)`:
1. Validates `effect in {EffectClass.READ, EffectClass.READ_HEAVY}` at registration time.
2. Initializes thread-local query buffer (`_reset_queries()`). Any concurrent fan-out inside the tool uses `core.tooling.parallel_map(keys, fn, max_workers=6)`, which binds the parent query list in each worker thread with `try/finally: bind_query_buffer(None)` (fixing dropped `-v` Webis queries in `daq1/server.py` L200–201, L448–449).
3. Runs input validation + normalization (`core/validation.py` + `core/normalization.py`):
   - Reject empty/whitespace/placeholder values (`""`, `"dummy"`, `"<partition>"`, etc.).
   - Strip Unicode weirdness and possessive wrappers (`"ATLAS's"` → `"ATLAS"`).
   - Resolve service-owned aliases (`tdaq_is_live/aliases.py`: `RunCntrl`/`RC` → `RunCtrl`, `LB` → `LumiBlock`; `tdaq_is_archive/catalog.py`: named series).
   - Case-insensitive match against real backend list.
   - On miss: check Levenshtein edit distance `<= 2` → return `available=False, reason="possible_typo", suggestions=[...], available_<kind>=[...]`; otherwise return strict `available=False` (`partition_not_in_is` / `invalid_class` / `server_required`) with real backend options.
4. Catches `ServiceError` and converts to `available=False` envelope.
5. Applies `cut()` (`MAX_TEXT=600`, `MAX_ITEMS=200`, `MAX_KEYS=100`) and `_enforce_byte_cap(65536)` (without dead `"conclusion"` key).
6. Validates against `ProvenanceEnvelope.model_validate(r)`.
7. Writes optional JSONL audit record to `TDAQ_SERVER_LOG` (thread-locked, includes tool name, args, latency, `available`, `reason`, byte size).
8. Attaches `_debug_queries` out-of-band for `bridge.py` to strip and print in `-v`.

#### Stage 7 — Read-Only Backend Clients (`services/is_live/` & `services/is_archive/`)
- **`services/is_live` (`tdaq_is_live/webis.py` + `tools/`):**
  - Lazy `WEBIS_URL` lookup (`config.webis_url()`), pooled `httpx.Client(follow_redirects=False)`.
  - Strict `_seg()` rejecting `/`, `\`, `\x00`, `\r`, `\n`, `?`, `#`, `.`, `..`, and passing the actual offending `obj` string in `object_url()` errors.
  - Endpoints: `/info/current`, `/info/current/<p>/is`, `/info/current/<p>/is/<s>`, `/info/current/<p>/is/<s>/<s>.<o>?format=json`.
  - Formats IS timestamps (`D/M/YY HH:MM:SS[.us]`) with `WEBIS_TZ` (`Europe/Zurich`) via `formatting.describe()`, treats `1/1/70` as unset, derives `transitionTime` unit (`"ms"` + `transition_time_seconds`) from IS attribute descriptions, and marks `complete=False` + structured `caveats` if `>100` controllers or any controller is unreadable.
- **`services/is_archive` (`tdaq_is_archive/pbeast.py` + `timeutil.py` + `series.py` + `tools/`):**
  - Lazy `PBEAST_URL` lookup, pooled `httpx.Client(verify=cern_ca_ctx, follow_redirects=False)`, bounded retry with jitter on `429/502/503/504`, URL userinfo redaction.
  - `series_id()` enforces strict identifier regex on `partition`/`class`/`attribute` and rejects `;`, whitespace, and control chars in `object`.
  - `timeutil.py` refuses naive timestamps without timezone, rejects DST skipped/repeated wall times (`ambiguous_time`), catches seasonal `CET`/`CEST` mismatches, rejects future windows, and enforces `MAX_WINDOW = 2h`.
  - `series.py` evaluates exact point-in-time states using P-BEAST `[ms, null]` end-of-validity markers (zero unverified staleness cutoffs), state transitions, durations, and time-weighted statistics.
  - `tools/` splits the 18 tools cleanly into `discovery.py`, `run_control.py`, and `metrics.py`; `get_controllers_at` checks controller count before regex fan-out and refuses `>100` with `too_many_objects` + `controller_names`.

#### Stage 8 — Live-Freshness & No-Tool Verification (`tdaq_runtime/guardrails/freshness.py`)
- Evaluated on `turn_msgs = msgs[len(prior):]`.
- If a tool was called (`used == True`): proceed to Stage 9 (Grounding v2).
- If no tool was called (`used == False`):
  - Check expanded `_TELEMETRY_CLAIM`: matches state verbs (`is`/`are`/`was`/`were`/`remains`/`stayed`/contractions `'s`/`isn't`/`wasn't` + optional `still`/`currently`/`now`/`not`/`already`) paired with any RC/PMG state (including all 6 STOP drain states `ROIBSTOPPED`, `DCSTOPPED`, `HLTSTOPPED`, `SFOSTOPPED`, `GTHSTOPPED` and `ABSENT`), `"in a fault state"`, `fault=true|false`, `busy=true|false`, `run number/# N`, `lumiblock N`, event counts, or physical units (`Hz`, `kHz`, `MHz`, `GB/s`, `MB/s`, `B/s`, `GeV`).
  - If matched → retry once with `policy.no_tool_hint` (forcing a live/archive tool call). If the retry still omits tools → return `[Unverified: no <source> data was queried]\n<reply>`.
  - If not matched → direct pass-through (greetings, tool help, clarifying questions back to user, read-only refusals).

#### Stage 9 — Typed Grounding v2 (`tdaq_runtime/guardrails/grounding.py`)
Replaces flat regex scraping of serialized JSON with structured extraction over parsed tool envelopes:

```mermaid
flowchart LR
    TJ["Parsed Tool JSON(s)\n(+ question text;\n+ prior archive tools if is_archive)"] --> STRIP["1. Strip Non-Telemetry Keys\ndetail · header · summary · note · *_note\nsource · series · descriptions · warning · cause"]
    STRIP --> EXT["2. Typed Fact Extractor\n- exact_ids (run_number, lumiblock, pid)\n- numbers (telemetry floats/ints)\n- times + zones & dates\n- states (FSM/supervision/process)\n- booleans (fault, busy, recording_enabled)"]
    ANS["Model Final Answer"] --> CHK["3. Verifier\n- Exact ID check (NO SCALES!)\n- Bounded tol (<=1% for >=100, +-0.5 small)\n- Clock time + zone label match\n- Contradictory state/boolean check"]
    EXT --> CHK
    CHK -->|"All verified"| PASS["Return Clean Answer"]
    CHK -->|"Mismatch"| FLAG["Append [Check: not found in tool results,\nverify before use: ...] (never rewrite)"]
```

Specifically closes every verified grounding hole on `testing`:
1. `run_number=512345` will **not** validate `"Run 512"` (`exact_ids` bypasses `SCALES`).
2. `rate=1400` will **not** validate `"1000 Hz"` (bounded rounding tolerance replaces `0.5 * 10**trailing_zeros`).
3. `"last_n must be between 1 and 100"` inside `detail` will **not** validate a fabricated `100`.
4. Claiming `"ATLAS is RUNNING"` when tools returned `state="CONNECTED"`, or `"no faults"` when `fault=True`, is flagged.
5. `is_archive` follow-ups referencing Turn-1 archived facts pass cleanly without false `[Check:]` warnings; `is_live` turns never ground against Turn-1 live snapshots.

#### Stage 10 — History Commit, Observability & Audit Trail
- **History commit gate (`agent/cli.py`):** Appends `(user, assistant)` only if `history_enabled` AND the reply does **not** start with `[No answer`, `[Unverified`, and does **not** contain `[Check:`. For `is_live`, stamps the saved assistant turn with `[Live snapshot at HH:MM:SS TZ — call a tool to re-check current status]`.
- **Three synchronized observability outputs:**
  1. **Interactive `-v` console stream:** `[llm]` UTC+CERN timestamp → `[tool]` name/args → `[webis]`/`[pbeast]` exact GET URLs → `[tool]` elapsed seconds.
  2. **Execution trace (`TDAQ_TRACE` JSONL via `agent/trace.py`):** Context-var isolated per request; logs timestamp, model, question, answer, `checks`, `ungrounded`, `calls` (tool, args, latency, `available`, char length), and total seconds.
  3. **Server audit log (`TDAQ_SERVER_LOG` JSONL via `core/tooling.py`):** Thread-locked per-tool call log recording tool, args, elapsed seconds, `available`, `reason`, and serialized size.

---

## 4. End-to-End Multi-Turn & Clarification Scenario Matrix

Every conversational pattern below works end-to-end with `--history on` without a heavy state-machine clarification classifier:

| Scenario | Turn 1 Input | System Behavior (Turn 1) | Turn 2 Input | System Behavior (Turn 2) |
|---|---|---|---|---|
| **1. Typo clarification (`is_live`)** | `"Is ATLASs running?"` | Tool normalizer computes edit distance 1 → returns `available=False, reason="possible_typo", suggestions=["ATLAS"]`. Model asks *"Did you mean ATLAS?"* | `"Yes, ATLAS"` | History links `"Yes, ATLAS"` to Turn 1 → calls `get_run_state("ATLAS")` → verified answer. |
| **2. Missing timezone (`is_archive`)** | `"Was ATLAS running at 08:00 on 20 Oct 2025?"` | Stage 2 `input_gates.py` intercepts bare clock time (0 LLM calls) → asks *"CERN local time or UTC?"* and saves exchange to `history`. | `"CERN time"` | Stage 2 passes through → LLM sees Turn 1 + TZ question + `"CERN time"` → calls `get_state_at("ATLAS", "2025-10-20T08:00", timezone="CERN")`. |
| **3. Live freshness trap (`is_live`)** | `"Is ATLAS running?"` | Calls Webis `get_run_state("ATLAS")` → saved in `history` stamped `[Live snapshot at 14:05:12 CET — re-query...]`. | `"Is it still running?"` | Staleness tag prompts fresh call; if 20B model still skips tool, `freshness.py` catches `"still running"` and forces a fresh Webis call. |
| **4. Missing server / `>100` ctls** | `"List IS objects in initial"` | `list_is_objects` returns `available=False, reason="server_required", available_servers=["RunCtrl", ...]`. Model lists real servers and asks. | `"RunCtrl"` | History supplies `partition="initial"` + `server="RunCtrl"` → calls `list_is_objects("initial", "RunCtrl")`. |
| **5. Topic pivot mid-clarification** | `"List IS objects in initial"` (model asks which server) | Clarification Q&A saved in `history`. | `"Never mind, list all partitions"` | No rigid state machine to get stuck in → LLM immediately calls `list_partitions()`. |
| **6. Stateless benchmark (`--history off`)** | `"Is ATLAS running?"` | Calls `get_run_state("ATLAS")`; zero history stored. | `"And its run number?"` | No memory of `ATLAS` → asks *"Which partition?"* (100% isolated). |

---

## 5. End-to-End Scaling to All 5 Services & Phase 3 Orchestration

When Phase 3 triggers are met (a 3rd service such as `pmg` enters development, or an approved Web UI / unified chat is scheduled), every lower layer plugs in with **zero changes inside `is_live` or `is_archive`**:

```mermaid
sequenceDiagram
    actor Op as Shifter (Web UI / Unified CLI)
    participant GW as FastAPI Gateway + CERN OIDC (Phase 3)
    participant Router as Service Router + Disagreement Detector (Phase 3)
    participant Bridge as MCP Client Bridge (Streamable HTTP + service__ prefix)
    participant Live as services/is_live (Tier 3)
    participant PMG as services/pmg (Tier 2/3)
    participant ERS as services/ers (Tier 2)

    Op->>GW: "Why did TileCal stop?" (HTTPS + CERN SSO)
    GW->>Router: Session context + question
    Router->>Router: Select relevant services (is_live, pmg, ers -> <=15 active tools)
    par Parallel Read-Only MCP Calls (Streamable HTTP)
        Router->>Bridge: is_live__get_controllers(partition="ATLAS", name_contains="TileCal")
        Bridge->>Live: MCP tools/call
        Live-->>Bridge: ProvenanceEnvelope (vocabulary="rc.fsm", state="INITIAL", errorReasons=[])
        Bridge-->>Router: Typed rc.fsm envelope
    and
        Router->>Bridge: pmg__get_process_status(partition="ATLAS", app="TileCal")
        Bridge->>PMG: MCP tools/call
        PMG-->>Bridge: ProvenanceEnvelope (vocabulary="pmg.process", state="RUNNING", resident_gb=1.9)
        Bridge-->>Router: Typed pmg.process envelope
    and
        Router->>Bridge: ers__summarise_issues(partition="ATLAS", app="TileCal", window="30m")
        Bridge->>ERS: MCP tools/call
        ERS-->>Bridge: ProvenanceEnvelope (vocabulary="ers.issue", caveats=[throttling])
        Bridge-->>Router: Typed ers.issue envelope
    end
    Router->>Router: Disagreement check: rc.fsm:INITIAL vs pmg.process:RUNNING (distinct StateTokens -> hung startup, not a crash)
    Router->>GW: Grounded synthesis + Transparency Drawer payload (tools, GET URLs, caveats)
    GW-->>Op: SSE stream: "TileCal did not stop; OS process is alive (pmg.process:RUNNING) while RC remains rc.fsm:INITIAL (hung startup)."
```

### Five-Service Tier & Safety Alignment

| Service | Tier | Backend | Key Envelope / Safety Specialisation |
|---|---|---|---|
| **`services/is_live`** | Tier 3 | Webis REST (`HTTP GET`) | `rc.fsm` / `is.generic`, strict `available=False` + typo guard, live-freshness protection, `100`-controller cap. |
| **`services/is_archive`** | Tier 2 | P-BEAST REST (`HTTPS GET` + CERN CA) | `rc.fsm` / `is.generic`, strict DST/TZ + `2h` cap, missing-timezone pre-check, `100`-controller regex refusal. |
| **`services/pmg`** *(Phase 3)* | Tier 2/3 | P-BEAST / Webis IS | `pmg.process` vocabulary, 15 s cadence caveat, differenced CPU metrics, `link_client` (`SUBSCRIBE`) & unbounded `procFiles` refused. |
| **`services/config_oks`** *(Phase 3)* | Tier 1 | OKS reader / `webis_server` REST | `oks.config` exposed primarily as **MCP Resources** (`@mcp.resource`) + bounded read lookups. |
| **`services/ers`** *(Phase 3)* | Tier 2/3 | Splunk REST / `webis_server` SSE | `ers.issue`, mandatory narrowing, aggregation-first (`summarise_issues`), causal chains by `gh`, `throttling`/`no_debug`/`ingestion_filter` caveats, `subscribe_live` (`SUBSCRIBE`) refused. |

---

## 6. End-to-End Evaluation & CI Pipeline (`evals/`)

```mermaid
flowchart TB
    PR["Pull Request\n(path-scoped: contracts / runtime / is_live / is_archive)"] --> LINT["1. Static Quality Gates\nruff · mypy · import-linter (zero cross-service / LLM leaks)"]
    LINT --> UNIT["2. Unit & Protocol-Surface Tests\npytest · readOnlyHint & EffectClass probes · WP2 test_collision.py"]
    UNIT --> OFF["3. Tier 1 Offline Eval (evals/runners/offline.py, <10s, 0 LLM)\n- datasets/v1/common/guardrails.yaml (table paste, TZ, freshness, negative controls)\n- datasets/v1/common/grounding.yaml (synthetic corrupted answers -> recall)\n- Mock MCP flows over synthetic/redacted fixtures/"]
    OFF --> MERGE["PR Merge Gate"]

    MERGE -.->|"Pre-Release / Prompt & Model Changes\n(CERN VPN + Webis SSH)"| LIVE["4. Tier 2 Live Benchmark (evals/runners/live.py)\n- datasets/v1/{is_live,is_archive}/{single_turn,multi_turn}.yaml\n- Models: gpt-oss-20b, qwen3.8-27b-fp16 (3 repeats, temp=0, seed=0)\n- Dynamic oracle (is_live) vs exact facts (is_archive)\n- Metrics: correctness · pass^k · Coverage@Acc · latency · agent+server RSS"]
    LIVE --> OUT["Timestamped JSON + Markdown Report\n(evals/results/ gitignored · summaries -> docs/BENCHMARKING.md)"]
```

- **Why two tiers:** Tier 1 gives deterministic, zero-cost regression gating on every PR without CERN VPN or LLM quota; Tier 2 delivers full Deliverable 2 multi-model reproducibility (`pass^k`), abstention (`Coverage@Acc`), multi-turn freshness verification, and combined agent + MCP server memory measurement against live testbed infrastructure.
