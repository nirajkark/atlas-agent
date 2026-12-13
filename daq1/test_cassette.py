import cassette


def test_recorder_matches_without_host_or_port():
    r = cassette.recorder()
    assert tuple(r.match_on) == ("method", "path", "query")
    assert r.record_mode == "none" and r.serializer == "json"


def test_a_request_may_be_replayed_more_than_once():
    assert cassette.CASSETTE_OPTIONS["allow_playback_repeats"] is True
