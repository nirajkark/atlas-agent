"""Tests for `tdaq_contracts.time`: CERN timezone and `describe()` formatting."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tdaq_contracts import CERN, describe
from tdaq_contracts.time import describe as describe_from_module


def test_cern_timezone_and_reexports():
    assert CERN.key == "Europe/Zurich"
    assert describe is describe_from_module


def test_describe_names_both_zones_and_rejects_naive_datetime():
    summer = describe(datetime(2025, 5, 15, 3, 55, tzinfo=UTC))
    assert summer == {
        "cern_local": "2025-05-15 05:55:00 CEST",
        "utc": "2025-05-15 03:55:00 UTC",
    }

    winter = describe(datetime(2026, 12, 20, 9, 15, tzinfo=UTC))
    assert winter == {
        "cern_local": "2026-12-20 10:15:00 CET",
        "utc": "2026-12-20 09:15:00 UTC",
    }

    with pytest.raises(ValueError, match="timezone-aware"):
        describe(datetime(2025, 5, 15, 3, 55))
