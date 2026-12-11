from datetime import datetime, timezone

from tdaq_common import provenance, tdaq


def test_root_controller_per_partition():
    assert tdaq.root_controller("initial") == "DefaultRootController"
    assert tdaq.root_controller("ATLAS") == "RootController"


def test_describe_names_both_zones():
    d = tdaq.describe(datetime(2025, 5, 15, 3, 55, tzinfo=timezone.utc))
    assert d == {"cern_local": "2025-05-15 05:55:00 CEST", "utc": "2025-05-15 03:55:00 UTC"}


def test_provenance_accepts_tool_fields():
    p = provenance.check({"available": True, "time": tdaq.describe(datetime.now(timezone.utc)),
                          "basis": "same value archived before and after", "state": "RUNNING"})
    assert p.available and p.state == "RUNNING"
