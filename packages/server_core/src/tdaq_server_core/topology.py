"""Shared TDAQ topology helpers (root run-controller naming across partitions)."""

from __future__ import annotations

from collections.abc import Mapping

# The top run controller is not called RootController everywhere: in partition `initial` it is
# DefaultRootController (P-BEAST, 2026-12-10).
ROOT_CONTROLLER: dict[str, str] = {"initial": "DefaultRootController"}


def root_controller(partition: str, overrides: Mapping[str, str] | None = None) -> str:
    """Name of the top run controller for `partition`, without the `RunCtrl.` prefix."""
    mapping = overrides if overrides is not None else ROOT_CONTROLLER
    return mapping.get(partition, "RootController")


__all__ = ["ROOT_CONTROLLER", "root_controller"]
