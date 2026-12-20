from tdaq_common import servers as common_servers

import pbeast


def test_get_json_records_exact_pbeast_query(fake_pbeast):
    fake_pbeast(200, body=[{"target": "ATLAS.RCStateInfo.state.RunCtrl.RootController", "datapoints": []}])
    common_servers._reset_queries()
    pbeast.read_series("ATLAS.RCStateInfo.state.RunCtrl.RootController", 1760940000, 1760943600)
    qs = common_servers._pop_queries()
    assert len(qs) == 1
    assert qs[0]["service"] == "pbeast"
    assert "readSeries?" in qs[0]["url"]
    assert "readRawData=true" in qs[0]["url"]
    assert "isRegexp=false" in qs[0]["url"]
    assert "from=1760940000" in qs[0]["url"]


def test_series_id_rejects_semicolon_and_whitespace():
    import pytest
    from errors import PBeastError

    assert pbeast.series_id("ATLAS", "RCStateInfo", "state", "RunCtrl.RootController") == (
        "ATLAS.RCStateInfo.state.RunCtrl.RootController"
    )
    with pytest.raises(PBeastError):
        pbeast.series_id("ATLAS", "RCStateInfo", "state", "a;b")
    for bad_obj in ("RunCtrl.Root Controller", "a\tb", "a\nb", "a\r\nb", " leading"):
        with pytest.raises(PBeastError) as exc:
            pbeast.series_id("ATLAS", "RCStateInfo", "state", bad_obj)
        assert exc.value.code == "bad_name"
