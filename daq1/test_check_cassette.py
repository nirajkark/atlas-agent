import pytest

import cassette
import check_cassette
import webis
from fake_webis import FakeWebis


@pytest.fixture
def fake(monkeypatch):
    f = FakeWebis({"/info/current": (200, ["ATLAS", "initial"])})
    monkeypatch.setattr(webis, "WEBIS_URL", f.url)
    yield f
    cassette.stop()
    f.close()


def record(path, calls):
    cassette.start(path, mode="once")
    for c in calls:
        try:
            c()
        except webis.WebisError:
            pass
    cassette.stop()


def test_interactions_reads_path_status_and_body(fake, tmp_path):
    tape = tmp_path / "s.json"
    record(tape, [webis.list_partitions, lambda: webis.list_servers("NOPE")])
    got = check_cassette.interactions(tape)
    assert got[0] == {"path": "/info/current", "query": "format=json", "status": 200,
                      "body": ["ATLAS", "initial"]}
    assert got[1]["status"] == 404 and got[1]["body"]["error"] == "invalid_object"
