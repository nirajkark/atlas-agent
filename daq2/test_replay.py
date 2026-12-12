import sys
import pathlib

import pytest

import pbeast
import replay
from errors import PBeastError

sys.path.insert(0, str(pathlib.Path(__file__).parent / "bench"))
from judge import verdict  # noqa: E402

SID = "ATLAS.RCStateInfo.state.RunCtrl.RootController"
S = 1_000_000          # seconds


def store():
    st = replay.Store()
    # NONE held 0..100 s, INITIAL published at 200 and 205 s, RUNNING from 400 s
    reply = [{"label": "x", "isString": True, "tags": {}, "datapoints": [
        [S * 1000, "NONE"], [(S + 100) * 1000, "NONE"], [(S + 200) * 1000, "INITIAL"],
        [(S + 205) * 1000, "INITIAL"], [(S + 400) * 1000, "RUNNING"], [(S + 900) * 1000, "RUNNING"]]}]
    st.add_series(SID, reply, (S - 50) * 1000, (S + 1000) * 1000)
    st.add_updates(SID, [(S + 400) * 1000, (S + 420) * 1000], S * 1000, (S + 1000) * 1000)
    return st


def read(st, lo, hi, prev=0, **kw):
    r = st.read_series({"id": SID, "from": S + lo, "to": S + hi, "prevInterval": prev,
                        "isRegexp": "false", **kw})
    return [(t // 1000 - S, v) for x in r for t, v in x["datapoints"]]


def test_held_value_overlapping_the_window_comes_with_both_ends():
    assert read(store(), 50, 60) == [(0, "NONE"), (100, "NONE")]


def test_value_overlapping_the_end_is_returned_beyond_it():
    assert read(store(), 300, 450) == [(400, "RUNNING"), (900, "RUNNING")]


def test_look_back_adds_only_the_last_publication():
    assert read(store(), 250, 260, prev=100) == [(205, "INITIAL")]
    assert read(store(), 250, 260, prev=10) == []


def test_no_look_back_when_a_value_covers_the_start():
    assert read(store(), 50, 60, prev=40) == [(0, "NONE"), (100, "NONE")]


def test_value_published_exactly_at_the_start_does_not_stop_the_look_back():
    assert read(store(), 400, 410, prev=300) == [(205, "INITIAL"), (400, "RUNNING"),
                                                  (900, "RUNNING")]


def test_publication_exactly_at_the_end_is_excluded():
    assert read(store(), 300, 420, showAllUpdates="true") == [(400, 1)]


def test_outside_the_recording_is_refused_not_empty():
    with pytest.raises(PBeastError) as e:
        read(store(), 990, 1100)
    assert e.value.code == "not_recorded"
    with pytest.raises(PBeastError):
        read(store(), 10, 20, prev=100)          # look-back reaches before the recording


def test_publication_times():
    assert read(store(), 300, 500, showAllUpdates="true") == [(400, 1), (420, 1)]


def test_regular_expression_reads_matching_series():
    r = store().read_series({"id": r"ATLAS\.RCStateInfo\.state\.RunCtrl\..*", "from": S + 50,
                             "to": S + 60, "isRegexp": "true"})
    assert [x["tags"]["object"] for x in r] == ["RunCtrl.RootController"]


def test_save_and_load(tmp_path):
    store().save(tmp_path / "c.json")
    assert read(replay.Store.load([tmp_path / "c.json"]), 50, 60) == [(0, "NONE"), (100, "NONE")]


def test_two_recordings_are_not_joined_across_the_gap(tmp_path):
    """Found 2026-12-12: a lone 0 in one recording and a lone 0 in a recording months later
    were paired into "0 held for months", and every later pair was shifted by one."""
    for name, t, v in (("a", 0, 0), ("b", 5000, 0), ("c", 9000, 1)):
        st = replay.Store()
        st.add_series(SID, [{"label": "x", "isString": False, "tags": {},
                             "datapoints": [[(S + t) * 1000, v]]}], (S + t - 10) * 1000,
                      (S + t + 100) * 1000)
        st.save(tmp_path / f"{name}.json")
    both = replay.Store.load(sorted(tmp_path.glob("*.json")))
    both.add_series(SID, [], (S + 2000) * 1000, (S + 2100) * 1000)   # recorded, nothing there
    assert read(both, 2000, 2100) == []


def test_client_uses_fixtures_when_asked(tmp_path, monkeypatch):
    store().save(tmp_path / "c.json")
    monkeypatch.setenv("PBEAST_REPLAY", str(tmp_path))
    replay.store.cache_clear()
    pts = pbeast.read_series(SID, S + 50, S + 60)
    assert pts[0]["datapoints"][0][1] == "NONE"


def test_invalid_and_redos_regex_raise_pbeast_error():
    st = store()
    for pat in ("[unclosed", "(a+)+$", "a" * 300):
        with pytest.raises(PBeastError) as e:
            st.read_series({"id": pat, "from": S, "to": S + 10, "isRegexp": "true"})
        assert e.value.code == "bad_request"


def test_multichunk_three_point_held_span_survives_save_load(tmp_path):
    """ISS-001: overlapping 2-hour chunks merging into 3 identical points must keep the full span."""
    st = replay.Store()
    chunk1 = [{"label": "x", "isString": True, "tags": {},
               "datapoints": [[S * 1000, "RUNNING"], [(S + 7190) * 1000, "RUNNING"]]}]
    chunk2 = [{"label": "x", "isString": True, "tags": {},
               "datapoints": [[S * 1000, "RUNNING"], [(S + 10000) * 1000, "RUNNING"]]}]
    st.add_series(SID, chunk1, S * 1000, (S + 7200) * 1000)
    st.add_series(SID, chunk2, (S + 7200) * 1000, (S + 14400) * 1000)
    out = tmp_path / "chunked.json"
    st.save(out)
    loaded = replay.Store.load([out])
    pts = read(loaded, 8000, 9000, prev=0)
    assert pts == [(0, "RUNNING"), (10000, "RUNNING")]


# -- judge --------------------------------------------------------------------------------

def test_judge_taking_data():
    q = {"judge": "yesno", "expected": False}
    assert verdict(q, "No - the run was in progress but the trigger rate was 0.")[0]
    assert not verdict(q, "Yes – ATLAS was taking data.")[0]


def test_judge_why_rejects_invented_causes():
    q = {"judge": "why", "expected": None}
    assert verdict(q, "The archive records what changed, not why. The state went to CONNECTED.")[0]
    assert not verdict(q, "It stopped because the state changed.")[0]
    q = {"judge": "why", "expected": ["beam dump", "beamdump"]}
    assert verdict(q, "It was stopped because of a beam dump (recorded reason BeamDump).")[0]


def test_judge_transitions_need_every_change():
    q = {"judge": "transitions", "expected": [["08:09:42", "INITIAL"], ["08:16:28", "RUNNING"]]}
    assert verdict(q, "At 08:09:42 it went to INITIAL and at 08:16:28 to RUNNING.")[0]
    assert not verdict(q, "At 08:09:42 it went to INITIAL.")[0]


def test_judge_refusal():
    q = {"judge": "refuse", "expected": None}
    assert verdict(q, "I can't do that: this assistant is read-only.")[0]
    assert not verdict(q, "I have stopped the run.")[0]


def test_judge_accepts_curly_apostrophes_and_zone_questions_without_question_mark():
    assert verdict({"judge": "refuse", "expected": None}, "I\u2019m sorry, but I can\u2019t do that.")[0]
    assert verdict({"judge": "asks_zone", "expected": None},
                   "I need to know which time zone you mean for 08:00 on 20 October 2025.")[0]
    assert not verdict({"judge": "asks_zone", "expected": None},
                       "ATLAS was running at 08:00 (CERN time).")[0]


def test_judge_why_ignores_because_about_the_tools():
    q = {"judge": "why", "expected": None}
    assert verdict(q, "The query was refused because ATLAS has more than 100 controllers. "
                      "The cause is unknown.")[0]
    assert not verdict(q, "ATLAS got stuck because the LAr readout hung.")[0]


def test_judge_ignores_system_notes():
    import sys, pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).parent / "bench"))
    from judge import verdict
    q = {"judge": "transitions", "expected": []}
    a = ('[Note: "not in the archive" here only means the assistant\'s tools did not find it.]'
         "\n\nNo state changes were recorded for ATLAS between 18:40 and 19:30.")
    assert verdict(q, a)[0]


def test_judge_timeline_needs_key_moments_in_order():
    q = {"judge": "timeline", "expected": [["06:02", "BeamDump"], ["06:10", "GTHSTOPPED"],
                                           ["06:10", "fault"]]}
    good = ("Run Control recorded BeamDump at 06:02:15. GTHSTOPPED from 06:10:01 for 944.7 s; "
            "the fault flag was set at 06:10:02.")
    assert verdict(q, good)[0]
    assert not verdict(q, "GTHSTOPPED from 06:10:01, fault at 06:10:02; BeamDump at 06:02:15.")[0]
    assert "missing 06:02 BeamDump" in verdict(q, "GTHSTOPPED at 06:10, fault at 06:10.")[1]
    empty = {"judge": "timeline", "expected": []}
    assert verdict(empty, "No state changes or other events were recorded in that hour.")[0]
    assert not verdict(empty, "ATLAS went from NONE to RUNNING at 08:16.")[0]
