# `tdaq-cli` — Process 2 Interactive CLI Agents & REPL (`apps/cli/`)

Process 2 terminal CLI entrypoints (`tdaq-is-live` and `tdaq-is-archive`) and shared `readline`/bracketed-paste REPL (`tdaq_cli.repl`).

- **Strict Process 2 isolation:** Depends only on `tdaq-contracts`, `tdaq-guardrails`, and `tdaq-agent`. Never imports `tdaq_is_live`, `tdaq_is_archive`, or `tdaq_server_core` (enforced by `import-linter`).
- **Dual MCP transport support:** Spawns the corresponding Process 1 MCP server over `stdio` by default, or connects to an already-running Streamable HTTP server via `--mcp-url`.
- **Built on headless `tdaq_agent` profiles & primitives:** Delegates prompts, policies, partition discovery, and MCP server configs to `tdaq_agent.profiles.{is_live,is_archive}` so future `apps/api` (FastAPI) and `evals` share the exact same behavior with zero CLI or `readline` coupling.

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `AIGW_API_KEY` | *(required)* | CERN AI Gateway API key (env, repo root `.env`, or the service's own `.env`) |
| `TDAQ_HISTORY` | `on` | Default interactive conversation history mode (`on` or `off`) |
| `TDAQ_GROUNDING` | `mark` | Typed Grounding v2 mode (`mark` or `off`), read lazily per session |
| `TDAQ_TRACE` | *(unset)* | Optional JSONL trace output file for per-turn tool calls, checks, and answers |

## Usage

### Live IS CLI (`tdaq-is-live`)
```bash
# Interactive REPL (history ON by default, live snapshot stamping enabled)
uv run tdaq-is-live -v -w http://127.0.0.1:8080

# Single question with verbose LLM timestamps and Webis GET URLs
uv run tdaq-is-live -v -q "What is the current Run Control state of partition initial?"

# Reproducible single-turn / history-off mode
uv run tdaq-is-live --no-history -m gpt-oss-20b --seed 0 --profile run_control

# Connect to a running Streamable HTTP MCP server instead of spawning stdio
uv run tdaq-is-live --mcp-url http://127.0.0.1:8001/mcp -v
```

### Archived IS CLI (`tdaq-is-archive`)
```bash
# Interactive REPL (history ON, prior-turn raw tool grounding enabled)
uv run tdaq-is-archive -v

# Single question
uv run tdaq-is-archive -v -q "Was ATLAS running at 08:00 CERN time on 20 October 2025?"

# Reproducible run with history disabled
uv run tdaq-is-archive --no-history -v -m qwen3.8-27b-fp16 --seed 0

# Connect to a running Streamable HTTP MCP server
uv run tdaq-is-archive --mcp-url http://127.0.0.1:8002/mcp -v
```

### Interactive REPL Commands
- `/reset` — clear conversation history and archived prior tool-result ring buffer
- `/history on` / `/history off` — toggle conversation history mid-session
- `/exit` (or `Ctrl-D`) — quit cleanly

## Offline Tests

```bash
uv run pytest apps/cli/tests
```
