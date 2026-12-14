"""Offline unit tests for DAQ-2 summarize_period (A4), Grafana deep-links (A6), and glossary (A8)."""

from datetime import datetime, timezone

import analytics
import pbeast
import server as srv
from tdaq_common import provenance


def _fn(tool_obj):
    return getattr(tool_obj, "fn", tool_obj)


def test_grafana_url_none_when_unset_and_builds_ms_query_when_configured(monkeypatch):
    monkeypatch.delenv("GRAFANA_URL", raising=False)
    a = datetime(2025, 10, 20, 6, 0, 0, tzinfo=timezone.utc)
    b = datetime(2025, 10, 20, 7, 0, 0, tzinfo=timezone.utc)
    assert analytics.grafana_url(a, b, "ATLAS") is None

    monkeypatch.setenv("GRAFANA_URL", "https://grafana.example.org/d/basic-atlas?orgId=1")
    url = analytics.grafana_url(a, b, "ATLAS")
    assert url is not None
    assert url.startswith("https://grafana.example.org/d/basic-atlas?")
    assert f"from={int(a.timestamp() * 1000)}" in url
    assert f"to={int(b.timestamp() * 1000)}" in url
    assert "var-partition=ATLAS" in url and "orgId=1" in url

    # Non-http schemes are rejected
    assert analytics.grafana_url(a, b, "ATLAS", base_url="javascript:alert(1)") is None


def test_summarize_period_composes_timeline_durations_and_grafana(monkeypatch):
    t0 = int(datetime(2025, 10, 20, 6, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    t1 = int(datetime(2025, 10, 20, 6, 15, 0, tzinfo=timezone.utc).timestamp() * 1000)
    t2 = int(datetime(2025, 10, 20, 6, 30, 0, tzinfo=timezone.utc).timestamp() * 1000)

    def fake_read(sid, start, end, prev_seconds=60, regexp=False):
        if "RCStateInfo.state" in sid:
            return [{"name": sid, "isString": True, "datapoints": [[t0, "NONE"], [t1, "RUNNING"], [t2, "RUNNING"]]}]
        if "LumiBlock.RunNumber" in sid:
            return [{"name": sid, "isString": False, "datapoints": [[t1, 512345]]}]
        if "HLTSV.Rate" in sid:
            return [{"name": sid, "isString": False, "datapoints": [[t1, 95000.0], [t2, 94000.0]]}]
        if "LHC.BeamMode" in sid:
            return [{"name": sid, "isString": True, "datapoints": [[t0, "STABLE BEAMS"]]}]
        return []

    monkeypatch.setattr(pbeast, "read_series", fake_read)
    monkeypatch.setattr(pbeast, "read_updates",
                        lambda sid, s, e: [t1, t1 + 240_000, t1 + 480_000, t1 + 720_000, t2])
    monkeypatch.setenv("GRAFANA_URL", "https://grafana.example.org/d/basic")

    r = _fn(srv.summarize_period)(start="2025-10-20T08:00", end="2025-10-20T08:30",
                                  timezone="CERN", partition="ATLAS")
    assert r["available"] is True
    assert r["runs"] == [512345]
    assert r["running_seconds"] == 900.0
    assert r["window_seconds"] == 1800.0
    assert r["beam_modes"] == ["STABLE BEAMS"]
    assert r["grafana_url"].startswith("https://grafana.example.org/d/basic?")
    assert "512345" in r["conclusion"] and "900s" in r["conclusion"]
    provenance.check(r)


def test_daq2_explain_tdaq_term():
    r = _fn(srv.explain_tdaq_term)("live_fraction")
    assert r["available"] is True and r["term"] == "live_fraction"
    assert "percentage" in r["summary"].lower()
    provenance.check(r)
