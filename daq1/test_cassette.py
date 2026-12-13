import cassette


def test_recorder_matches_without_host_or_port():
    r = cassette.recorder()
    assert tuple(r.match_on) == ("method", "path", "query")
    assert r.record_mode == "none" and r.serializer == "json"


def test_a_request_may_be_replayed_more_than_once():
    assert cassette.CASSETTE_OPTIONS["allow_playback_repeats"] is True


def test_scrub_request_removes_the_address_and_headers():
    from vcr.request import Request
    r = Request("GET", "http://127.0.0.1:8081/info/current/ATLAS/is?format=json", None,
                {"User-Agent": "python-httpx", "Host": "127.0.0.1:8081"})
    out = cassette.scrub_request(r)
    assert out.uri == "http://webis/info/current/ATLAS/is?format=json"
    assert dict(out.headers) == {}
