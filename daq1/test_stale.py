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


def run_state(monkeypatch, updated, state="RUNNING"):
    obj = {"name": "RunCtrl.RootController", "type": "RCStateInfo", "updated": updated,
           "source": "u", "attributes": {"state": state, "fault": False, "busy": False,
                                         "transitioning": False, "errorReasons": [],
                                         "badChildren": [], "lastTransitionName": "START"},
           "descriptions": {}}

    def get_object(p, server_, name, timeout=5.0):
        if name == "RootController":
            return obj
        raise server.webis.WebisError("invalid_object", "no", "u")
    monkeypatch.setattr(server.webis, "get_object", get_object)
    f = getattr(server.get_run_state, "fn", server.get_run_state)
    return f("mytest")


def test_a_stale_running_state_is_unknown_with_the_warning_first(at, monkeypatch):
    at("2026-12-13T06:27:08Z")
    r = run_state(monkeypatch, "23/11/26 21:07:58.967951")
    assert r["running"] is None and r["stale"] is True and r["state"] == "RUNNING"
    assert list(r)[0] == "conclusion" and "STALE" in r["conclusion"]
    assert "IS still shows RUNNING" in r["conclusion"]


def test_a_fresh_running_state_is_running(at, monkeypatch):
    at("2026-12-13T10:30:45Z")
    r = run_state(monkeypatch, "13/12/26 11:27:05.032500")
    assert r["running"] is True and r["stale"] is False and "conclusion" not in r
    assert r["is_updated_age_s"] == 220


def test_the_partition_listing_never_calls_a_stale_state_running(at, monkeypatch):
    at("2026-12-13T06:27:08Z")
    run_state(monkeypatch, "23/11/26 21:07:58.967951")        # installs the fake get_object
    monkeypatch.setattr(server.webis, "list_partitions", lambda timeout=5.0: ["mytest"])
    f = getattr(server.list_partitions, "fn", server.list_partitions)
    r = f(include_states=True)
    assert r["running"] == [] and r["unknown"][0]["stale"] is True
    assert "STALE state" in r["conclusion"] and "mytest (IS still shows RUNNING)" in r["conclusion"]
    assert "Currently running partitions" not in r["conclusion"]


def test_the_overview_puts_the_stale_warning_first(at, monkeypatch):
    at("2026-12-13T06:27:08Z")
    run_state(monkeypatch, "23/11/26 21:07:58.967951")
    f = getattr(server.get_partition_overview, "fn", server.get_partition_overview)
    r = f("mytest")
    assert list(r)[0] == "conclusion" and r["conclusion"].startswith("Unknown whether mytest")
    assert r["running"] is None


def test_the_agent_is_told_never_to_call_a_stale_state_current():
    import agent
    assert "stale=true" in agent.SYSTEM_PROMPT and "stale_note" in agent.SYSTEM_PROMPT


def test_run_info_flags_stale_when_root_controller_is_old(at, monkeypatch):
    at("2026-12-13T06:27:08Z")
    rc = {"name": "RunCtrl.RootController", "type": "RCStateInfo",
          "updated": "23/11/26 21:07:58.967951", "source": "u",
          "attributes": {"state": "RUNNING"}, "descriptions": {}}
    rp = {"name": "RunParams.RunParams", "type": "RunParams",
          "updated": "23/11/26 21:05:00.000000", "source": "u",
          "attributes": {"run_number": 160902, "run_type": "Physics", "recording_enabled": 0},
          "descriptions": {}}

    def get_object(p, srv, name, timeout=5.0):
        if (srv, name) == ("RunCtrl", "RootController"):
            return rc
        if (srv, name) == ("RunParams", "RunParams"):
            return rp
        raise server.webis.WebisError("invalid_object", "no", "u")

    monkeypatch.setattr(server.webis, "get_object", get_object)
    f = getattr(server.get_run_info, "fn", server.get_run_info)
    r = f("mytest")
    assert r["stale"] is True and r["run_number"] == 160902
    assert list(r)[0] == "conclusion" and "STALE" in r["conclusion"] and "160902" in r["conclusion"]
    assert "stale_note" in r and r["root_controller_age_s"] > 19 * 86400


def test_run_info_is_not_stale_when_root_controller_is_fresh_even_if_run_params_is_old(at, monkeypatch):
    at("2026-12-13T10:30:45Z")                                  # 11:30:45 CET
    rc = {"name": "RunCtrl.RootController", "type": "RCStateInfo",
          "updated": "13/12/26 11:27:05.032500", "source": "u",
          "attributes": {"state": "RUNNING"}, "descriptions": {}}
    # Run started 8 hours ago: RunParams.updated is 8h old, but RootController is fresh -> NOT stale
    rp = {"name": "RunParams.RunParams", "type": "RunParams",
          "updated": "13/12/26 03:27:05.000000", "source": "u",
          "attributes": {"run_number": 160999, "run_type": "Physics", "recording_enabled": 1},
          "descriptions": {}}

    def get_object(p, srv, name, timeout=5.0):
        if (srv, name) == ("RunCtrl", "RootController"):
            return rc
        if (srv, name) == ("RunParams", "RunParams"):
            return rp
        raise server.webis.WebisError("invalid_object", "no", "u")

    monkeypatch.setattr(server.webis, "get_object", get_object)
    f = getattr(server.get_run_info, "fn", server.get_run_info)
    r = f("mytest")
    assert r["stale"] is False and "conclusion" not in r and r["root_controller_age_s"] == 220


def test_run_timing_and_event_counters_flag_stale_root_controller(at, monkeypatch):
    at("2026-12-13T06:27:08Z")
    objects = {
        ("RunCtrl", "RootController"): ("23/11/26 21:07:58.967951", {"state": "RUNNING"}),
        ("RunParams", "RunInfo"): ("13/12/26 07:00:00.000000", {"activeTime": 120}),
        ("DF", "HLTSV.Events"): ("13/12/26 07:00:00.000000", {"LVL1Events": 42}),
    }

    def get_object(p, srv, name, timeout=5.0):
        if (srv, name) not in objects:
            raise server.webis.WebisError("invalid_object", "no", "u")
        upd, attrs = objects[(srv, name)]
        return {"name": f"{srv}.{name}", "type": "T", "updated": upd, "source": "u",
                "attributes": attrs, "descriptions": {}}

    monkeypatch.setattr(server.webis, "get_object", get_object)
    timing = getattr(server.get_run_timing, "fn", server.get_run_timing)("mytest")
    counters = getattr(server.get_event_counters, "fn", server.get_event_counters)("mytest")
    assert timing["stale"] is True and list(timing)[0] == "conclusion" and "STALE" in timing["conclusion"]
    assert counters["stale"] is True and list(counters)[0] == "conclusion" and "STALE" in counters["conclusion"]
