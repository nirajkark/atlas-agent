"""Canonical filesystem paths for `evals/` datasets, fixtures, and benchmark reports."""

from __future__ import annotations

import pathlib

EVALS_ROOT = pathlib.Path(__file__).resolve().parents[2]
DATASETS_V1 = EVALS_ROOT / "datasets" / "v1"
FIXTURES_DIR = EVALS_ROOT / "fixtures"
DEFAULT_OUTPUT_DIR = EVALS_ROOT / "results"

__all__ = [
    "DATASETS_V1",
    "DEFAULT_OUTPUT_DIR",
    "EVALS_ROOT",
    "FIXTURES_DIR",
]
