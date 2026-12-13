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


def test_scrub_response_keeps_only_the_content_type():
    resp = {"status": {"code": 200}, "body": {"string": "[]"},
            "headers": {"Content-Type": ["application/json"], "Server": ["webis on host-x"],
                        "Set-Cookie": ["s=1"], "Date": ["Sun, 13 Dec 2026"]}}
    assert cassette.scrub_response(resp)["headers"] == {"Content-Type": ["application/json"]}


def test_replay_of_a_missing_file_is_active_and_says_why(tmp_path):
    assert cassette.start(tmp_path / "nothing.json") is False
    assert cassette.active() and cassette.problem() == "recording not found: nothing.json"
    cassette.stop()
    assert not cassette.active() and cassette.problem() == ""


def test_fake_webis_answers_and_counts():
    import httpx
    from fake_webis import FakeWebis
    fake = FakeWebis({"/info/current": (200, ["ATLAS"])})
    try:
        assert httpx.get(fake.url + "/info/current").json() == ["ATLAS"]
        assert httpx.get(fake.url + "/nope").status_code == 404
        assert fake.hits == ["/info/current", "/nope"]
    finally:
        fake.close()
