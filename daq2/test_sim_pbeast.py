"""Unit and HTTP tests for sim_pbeast.py (ISS-026, ISS-039)."""

import threading

import httpx

import series
import sim_pbeast
import timeutil


def test_sim_read_series_emits_both_ends_and_keeps_running_valid_at_0830():
    """ISS-026: 08:30 CEST (T0+1800) inside RUNNING [T0+990, T0+3000] must be known."""
    raw = sim_pbeast.read_series(sim_pbeast.SID, sim_pbeast.T0 + 900, sim_pbeast.T0 + 1801)
    segs = series.segments(series.points(raw))
    at = series.value_at(segs, timeutil.from_millis((sim_pbeast.T0 + 1800) * 1000))
    assert at.known is True and at.value == "RUNNING"


def test_sim_supports_prev_interval_and_show_all_updates():
    raw_prev = sim_pbeast.read_series(sim_pbeast.SID, sim_pbeast.T0 + 3015, sim_pbeast.T0 + 3020,
                                      prev_seconds=60)
    assert raw_prev and raw_prev[0]["datapoints"][0][1] == "RUNNING"

    raw_ups = sim_pbeast.read_series(sim_pbeast.SID, sim_pbeast.T0 + 1700, sim_pbeast.T0 + 1900,
                                     show_all_updates=True)
    assert raw_ups and len(raw_ups[0]["datapoints"]) >= 8


def test_sim_http_handler_validates_params_and_routes():
    srv = sim_pbeast.ThreadingHTTPServer(("127.0.0.1", 0), sim_pbeast.Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        r_404 = httpx.get(f"{base}/wrong/path", timeout=5)
        assert r_404.status_code == 404 and "Content-Length" in r_404.headers

        r_bad = httpx.get(f"{base}/tdaq/pbeast/readSeries", params={"id": "x"}, timeout=5)
        assert r_bad.status_code == 400 and r_bad.json()["error"] == "bad_request"

        r_ok = httpx.get(f"{base}/tdaq/pbeast/readSeries", params={
            "id": sim_pbeast.SID, "from": sim_pbeast.T0 + 900, "to": sim_pbeast.T0 + 1801,
        }, timeout=5)
        assert r_ok.status_code == 200 and len(r_ok.json()) == 1
    finally:
        srv.shutdown()
        srv.server_close()
