from datetime import datetime, timezone
import pytest

from errors import PBeastError
import timeutil


def test_parse_requires_timezone_and_rejects_ambiguous_dst():
    with pytest.raises(PBeastError) as e1:
        timeutil.parse("2025-10-20T08:00", "")
    assert e1.value.code == "timezone_required"

    with pytest.raises(PBeastError) as e2:
        timeutil.parse("2025-03-30T02:30", "CERN")
    assert e2.value.code == "ambiguous_time"

    with pytest.raises(PBeastError) as e3:
        timeutil.parse("2025-10-20T08:00", "CET")
    assert e3.value.code == "ambiguous_time"

    t = timeutil.parse("2025-10-20T08:00", "CERN")
    assert t == datetime(2025, 10, 20, 6, 0, tzinfo=timezone.utc)
    assert timeutil.parse("2025-10-20T08:00", "cern_local") == t
    assert timeutil.parse("2025-10-20T08:00", "CERN time") == t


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
