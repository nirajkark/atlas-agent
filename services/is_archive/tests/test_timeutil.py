"""Unit tests for `tdaq_is_archive.timeutil`."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tdaq_is_archive.domain import timeutil
from tdaq_is_archive.errors import PBeastError


def test_parse_requires_timezone_and_rejects_ambiguous_dst():
    with pytest.raises(PBeastError) as e1:
        timeutil.parse("2025-10-20T08:00", "")
    assert e1.value.code == "timezone_required"
    assert "ask the user" in e1.value.detail

    with pytest.raises(PBeastError) as e2:
        timeutil.parse("2025-03-30T02:30", "CERN")
    assert e2.value.code == "ambiguous_time"

    with pytest.raises(PBeastError) as e3:
        timeutil.parse("2025-10-20T08:00", "CET")
    assert e3.value.code == "ambiguous_time"

    t = timeutil.parse("2025-10-20T08:00", "CERN")
    assert t == datetime(2025, 10, 20, 6, 0, tzinfo=UTC)
    assert timeutil.parse("2025-10-20T08:00", "cern_local") == t
    assert timeutil.parse("2025-10-20T08:00", "CERN time") == t


def test_parse_rejects_conflicting_timezone_and_date_only():
    with pytest.raises(PBeastError) as e1:
        timeutil.parse("2025-10-20T08:00+00:00", "CERN")
    assert e1.value.code == "conflicting_timezone"

    with pytest.raises(PBeastError) as e2:
        timeutil.parse("2025-10-20", "UTC")
    assert e2.value.code == "bad_time"


def test_describe_returns_dual_zone_cern_and_utc():
    t = datetime(2025, 10, 20, 6, 0, tzinfo=UTC)
    assert timeutil.describe(t) == {
        "cern_local": "2025-10-20 08:00:00 CEST",
        "utc": "2025-10-20 06:00:00 UTC",
    }


def test_check_window_enforces_2h_cap_and_order():
    a = timeutil.parse("2025-10-20T08:00", "UTC")
    b = timeutil.parse("2025-10-20T09:30", "UTC")
    timeutil.check_window(a, b)

    with pytest.raises(PBeastError) as e1:
        timeutil.check_window(b, a)
    assert e1.value.code == "bad_window"

    with pytest.raises(PBeastError) as e2:
        timeutil.check_window(a, timeutil.parse("2025-10-20T11:00", "UTC"))
    assert e2.value.code == "window_too_large"
