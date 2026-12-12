import pathlib
import sys

import backends


def test_both_servers_load_with_their_own_modules():
    one, two = backends.daq1(), backends.daq2()
    assert one.mcp.name == "atlas-is" and two.mcp.name == "atlas-pbeast"
    assert pathlib.Path(sys.modules["webis"].__file__).parent.name == "daq1"
    for local in ("catalog", "pbeast", "series", "timeutil", "timeline"):
        assert pathlib.Path(sys.modules[local].__file__).parent.name == "daq2", local


def test_loaded_once():
    assert backends.daq1() is backends.daq1() and backends.daq2() is backends.daq2()
