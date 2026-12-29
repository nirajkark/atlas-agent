"""Headless per-service agent profiles (prompts, policies, MCP configs, builders).

Shared by Process 2 consumers: `apps/cli`, `evals`, and future `apps/api` (FastAPI) /
`packages/orchestrator`. Strictly free of `readline`, `argparse`, and terminal I/O.
"""

from . import is_archive, is_live

__all__ = ["is_archive", "is_live"]
