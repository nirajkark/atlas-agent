"""Shared CLI argument parser, bracketed-paste terminal reader, and interactive REPL loop.

`readline` is strictly isolated to this module so `tdaq_agent`, `tdaq_guardrails`,
`tdaq_server_core`, and MCP servers remain completely free of terminal I/O side effects.
"""

from __future__ import annotations

import argparse
import os
import select
import sys
from collections.abc import Callable
from datetime import datetime

from tdaq_agent.events import EventSink
from tdaq_agent.factory import default_guardrail_config
from tdaq_agent.loop import Policy, run
from tdaq_agent.session import (
    MAX_HISTORY_TURNS,
    ToolResultRingBuffer,
    record_history_turn,
)
from tdaq_agent.trace import Trace
from tdaq_guardrails.pipeline import GuardrailPipeline

try:
    import readline  # enables arrow keys, line editing & bracketed paste on POSIX TTYs

    readline.parse_and_bind("set enable-bracketed-paste on")
except (ImportError, OSError, AttributeError):
    pass

DEFAULT_MODEL = "qwen3.8-27b-fp16"


def read_terminal_input(prompt: str = "\n> ", paste_drain_s: float = 0.05) -> str:
    """Read one user message from the terminal, coalescing a multi-line paste into ONE string.

    Plain `input()` reads one line per loop iteration, so pasting a 20-line table or terminal
    output executes 20 separate prompts autonomously. When stdin is a TTY, draining any remaining
    bytes buffered in fd 0 via `select` + `os.read` captures the entire paste as a single message
    (without desynchronizing GNU readline and Python's TextIOWrapper buffer).
    """
    first = input(prompt)
    try:
        if not sys.stdin.isatty():
            return first.strip()
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return first.strip()

    chunks: list[bytes] = []
    while True:
        try:
            ready, _, _ = select.select([fd], [], [], paste_drain_s)
        except (OSError, ValueError):
            break
        if not ready:
            break
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)

    if not chunks:
        return first.strip()
    extra = b"".join(chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
    return (first + "\n" + extra).strip()


def _default_history_mode() -> str:
    raw = os.environ.get("TDAQ_HISTORY", "on").strip().lower()
    return raw if raw in ("on", "off") else "on"


def build_arg_parser(
    description: str,
    *,
    default_model: str = DEFAULT_MODEL,
    extra_args: Callable[[argparse.ArgumentParser], None] | None = None,
) -> argparse.ArgumentParser:
    """Build the standard TDAQ CLI argument parser with optional service-specific flags."""
    history_default = _default_history_mode()
    guardrail_cfg = default_guardrail_config()
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument("-q", "--question", help="ask one question and exit")
    ap.add_argument(
        "-m",
        "--model",
        default=default_model,
        help=f"CERN AI Gateway model (default: {default_model})",
    )
    ap.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="print LLM request timestamps, tool calls, and backend HTTP queries",
    )
    ap.add_argument(
        "--history",
        choices=("on", "off"),
        default=history_default,
        help=f"conversation history in interactive mode (default: {history_default})",
    )
    ap.add_argument(
        "--no-history",
        action="store_true",
        help="disable conversation history (same as --history off)",
    )
    ap.add_argument(
        "--seed",
        type=int,
        default=0,
        help="random seed passed to the gateway for reproducibility (default: 0)",
    )
    ap.add_argument(
        "--mcp-url",
        default=None,
        help="connect to a running Streamable HTTP MCP server URL instead of spawning stdio",
    )
    ap.add_argument(
        "--guardrails",
        choices=("off", "deterministic", "shadow", "hybrid"),
        default=guardrail_cfg.mode.value,
        help=f"guardrail rollout mode (default: {guardrail_cfg.mode.value})",
    )
    ap.add_argument(
        "--judge-model",
        default=guardrail_cfg.judge_model,
        help=f"Tier 2 PRE_INPUT semantic classifier model (default: {guardrail_cfg.judge_model})",
    )
    if extra_args is not None:
        extra_args(ap)
    return ap


def history_enabled(args: argparse.Namespace) -> bool:
    """Resolve effective history flag from parsed CLI args (`--no-history` overrides `--history`)."""
    return getattr(args, "history", "on") == "on" and not getattr(args, "no_history", False)


async def run_repl(
    agent,
    policy: Policy,
    *,
    service_name: str,
    model: str,
    use_history: bool = True,
    stamp_live: bool = False,
    trace: Trace | None = None,
    max_history_turns: int = MAX_HISTORY_TURNS,
    input_fn: Callable[[str], str] = read_terminal_input,
    output_fn: Callable[[str], None] = print,
    now_fn: Callable[[], datetime] | None = None,
    on_event: EventSink | None = None,
    guardrails: GuardrailPipeline | None = None,
) -> None:
    """Run the shared interactive REPL loop for a TDAQ agent.

    Supports `/exit`, `/reset`, `/history on`, `/history off`, bounded `max_history_turns`
    history window, `should_save_to_history` filtering, optional live-snapshot stamping, and
    a bounded ring buffer of raw tool JSON dicts when `policy.ground_with_prior=True`.
    """
    hist_label = "ON" if use_history else "OFF"
    output_fn(
        f"{service_name} ({model}, history={hist_label}). "
        "Type /reset to clear history, /history on|off to toggle, /exit or Ctrl-D to quit."
    )
    history: list[dict[str, str]] = []
    tool_ring = ToolResultRingBuffer(max_turns=max_history_turns)

    while True:
        try:
            q = input_fn("\n> ")
        except (EOFError, KeyboardInterrupt):
            return
        cmd = " ".join(q.strip().lower().split())
        if not cmd:
            continue
        if cmd == "/exit":
            return
        if cmd == "/reset":
            history.clear()
            tool_ring.clear()
            output_fn("(Conversation history cleared.)")
            continue
        if cmd == "/history on":
            use_history = True
            output_fn("(Conversation history enabled.)")
            continue
        if cmd == "/history off":
            use_history = False
            output_fn("(Conversation history disabled.)")
            continue

        if trace is not None:
            trace.start()
        prior_tools = tool_ring.flatten() if (use_history and policy.ground_with_prior) else None
        res = await run(
            agent,
            q,
            policy,
            history=history if use_history else None,
            prior_tool_results=prior_tools,
            on_event=on_event,
            guardrails=guardrails,
        )
        if trace is not None:
            trace.write(q, res)
        output_fn(res.text)
        if use_history:
            saved = record_history_turn(
                history,
                q,
                res.text,
                stamp_live=stamp_live,
                now=now_fn() if now_fn is not None else None,
                max_turns=max_history_turns,
                blocked=res.blocked,
            )
            if saved and policy.ground_with_prior and res.tool_results:
                tool_ring.append(res.tool_results)


__all__ = [
    "DEFAULT_MODEL",
    "MAX_HISTORY_TURNS",
    "ToolResultRingBuffer",
    "build_arg_parser",
    "history_enabled",
    "read_terminal_input",
    "record_history_turn",
    "run_repl",
]
