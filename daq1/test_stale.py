from datetime import datetime, timezone

import pytest

import server


@pytest.fixture
def at(monkeypatch):
    def set_now(iso):
        t = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        monkeypatch.setattr(server.clock, "now", lambda: t)
    return set_now


def test_a_recent_state_is_not_stale(at):
    at("2026-12-13T10:30:45Z")                                  # 11:30:45 CET
    s = server.staleness("13/12/26 11:27:05.032500")
    assert s == {"is_updated_age_s": 220, "stale": False}


def test_a_19_day_old_state_is_stale(at):
    at("2026-12-13T06:27:08Z")
    s = server.staleness("23/11/26 21:07:58.967951")
    assert s["stale"] is True and s["is_updated_age_s"] > 19 * 86400
    assert s["stale_note"].startswith("STALE: the root controller last updated its state 19 days ago")


def test_just_over_an_hour_is_stale_just_under_is_not(at):
    at("2026-12-13T11:00:00Z")                                  # 12:00:00 CET
    assert server.staleness("13/12/26 11:00:01.0")["stale"] is False
    assert server.staleness("13/12/26 10:59:59.0")["stale"] is True


def test_unknown_times_flag_nothing(at, monkeypatch):
    at("2026-12-13T11:00:00Z")
    assert server.staleness("") == {"is_updated_age_s": None, "stale": False}
    monkeypatch.setattr(server.clock, "now", lambda: None)
    assert server.staleness("13/12/26 10:00:00.0") == {"is_updated_age_s": None, "stale": False}
