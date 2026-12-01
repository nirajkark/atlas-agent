from datetime import datetime, timezone

import probe

T = datetime(2025, 10, 20, 6, tzinfo=timezone.utc)


def test_probe_distinguishes_empty_from_failing(server):
    server(body=[])
    assert set(probe.check("ATLAS", T).values()) == {"no data in this window"}
    server(status=500, text="boom")
    assert all(v.startswith("server_error") for v in probe.check("ATLAS", T).values())


def test_probe_queries_are_ten_minutes(server):
    server(body=[])
    probe.check("ATLAS", T)
    assert all(int(r.url.params["to"]) - int(r.url.params["from"]) == 600 for r in server.seen)
