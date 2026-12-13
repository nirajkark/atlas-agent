from datetime import datetime, timedelta, timezone

import pytest

import timeline
from timeline import Event

T0 = datetime(2025, 5, 15, 4, 0, tzinfo=timezone.utc)


def at(s):
    return T0 + timedelta(seconds=s)


def test_events_are_ordered_by_time_then_kind():
    ev = [Event(at(10), "state", "b"), Event(at(5), "fault", "a"), Event(at(10), "beam", "c")]
    assert [e.text for e in timeline.ordered(ev)] == ["a", "c", "b"]


def test_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        timeline.ordered([Event(at(0), "gossip", "x"), Event(at(1), "state", "y")])


def segs(points):
    """[(seconds, value)] -> segments, as the server builds them."""
    import series
    return series.segments([series.Point(at(s), v) for s, v in points])


def test_state_changes_become_events():
    s = segs([(0, "CONNECTED"), (60, "CONNECTED"), (90, "RUNNING"), (400, "RUNNING")])
    (e,) = timeline.state_events(s, at(0), at(500))
    assert e.time == at(90) and e.text == "Run Control state CONNECTED -> RUNNING"
    assert e.detail["from"] == "CONNECTED" and e.detail["to"] == "RUNNING"


def test_changes_outside_the_window_are_left_out():
    s = segs([(0, "NONE"), (100, "INITIAL"), (200, "CONFIGURED")])
    assert [e.detail["to"] for e in timeline.state_events(s, at(150), at(500))] == ["CONFIGURED"]


def test_time_in_each_state_shows_a_slow_step():
    """Like E1: one stop step lasting about 15.7 minutes."""
    s = segs([(0, "RUNNING"), (100, "SFOSTOPPED"), (130, "GTHSTOPPED"), (1072, "CONNECTED")])
    ev = timeline.state_events(s, at(0), at(1200))
    assert [e.detail["held_seconds"] for e in ev] == [30, 942, 128]
    assert ev[-1].detail["held_to_end"] and "held_to_end" not in ev[0].detail


def test_end_of_validity_is_unknown_not_a_state():
    """Like E3: the root controller vanishes (ABSENT / not published) and comes back."""
    s = segs([(0, "RUNNING"), (50, None), (300, "NONE")])
    a, b = timeline.state_events(s, at(0), at(400))
    assert "no longer published" in a.text and "unknown" in a.text and a.detail["to"] is None
    assert b.text == "Run Control state published again: NONE (unknown before)"


def test_fault_flag_set_and_cleared():
    s = segs([(0, 0), (40, 0), (60, 1), (500, 1), (520, 0)])
    ev = timeline.fault_events(s, at(0), at(600), "RootController")
    assert [(e.time, e.text) for e in ev] == [(at(60), "RootController fault flag set"),
                                              (at(520), "RootController fault flag cleared")]


def test_fault_flag_as_boolean_and_unknown():
    s = segs([(0, False), (60, True), (90, None)])
    ev = timeline.fault_events(s, at(0), at(600), "RootController")
    assert [e.detail["fault"] for e in ev] == [True, None]

CAL = "Calorimeters: app in error (APPLICATION_ERROR)"
LAR = "LAr: app in error (APPLICATION_ERROR)"


def test_error_reasons_reported_and_cleared():
    s = segs([(0, []), (60, [[CAL]]), (90, [[CAL], [LAR]]), (300, [[LAR]]), (400, [])])
    ev = timeline.error_events(s, at(0), at(500), "RootController")
    assert [(e.time, e.text.split(": ", 1)[0], e.detail["child"]) for e in ev] == [
        (at(60), "RootController error reported", "Calorimeters"),
        (at(90), "RootController error reported", "LAr"),
        (at(300), "RootController error cleared", "Calorimeters"),
        (at(400), "RootController error cleared", "LAr")]
    assert ev[0].detail["code"] == "APPLICATION_ERROR"


def test_error_flood_is_summarised():
    many = [[f"App{i}: bad host (BAD_HOST)"] for i in range(213)]
    ev = timeline.error_events(segs([(0, []), (60, many)]), at(0), at(100), "RootController")
    assert len(ev) == 11 and ev[-1].detail["more"] == 203
    assert ev[-1].text == "RootController: 203 more errors reported at the same time"


def test_rate_anomalies_have_a_start_and_an_end():
    found = [{"kind": "dip", "_from": at(640), "_to": at(665), "lowest_hz": 33},
             {"kind": "zero_while_running", "_from": at(900), "_to": at(1200), "lowest_hz": 0}]
    ev = timeline.rate_events(found, at(1200), 9252.9)
    assert [(e.time, e.text) for e in ev] == [
        (at(640), "L1 rate dip starts (threshold 9252.9 Hz); lowest 33 Hz; lasts 25.0 s"),
        (at(665), "L1 rate dip ends"),
        (at(900), "L1 rate 0 Hz while RUNNING starts; lowest 0 Hz; lasts 300.0 s, still at the end "
                  "of the window")]


def test_beam_mode_changes():
    """Like E1: the beam is dumped, then the machine ramps down."""
    s = segs([(0, "STABLE BEAMS"), (50, "STABLE BEAMS"), (60, "BEAM DUMP"), (400, "RAMP DOWN")])
    ev = timeline.beam_events(s, at(0), at(500))
    assert [e.text for e in ev] == ["LHC beam mode STABLE BEAMS -> BEAM DUMP",
                                    "LHC beam mode BEAM DUMP -> RAMP DOWN"]


def test_recorded_stop_reason():
    """E1: StopWhileBeam published once at 06:02:15, BeamDump caused by LHC."""
    r = segs([(135, [["BeamDump"]])])
    c = segs([(135, [["LHC"]])])
    (e,) = timeline.stop_reason_events(r, c, at(0), at(500))
    assert e.text == "Stop reason recorded by Run Control: BeamDump (caused by LHC)"
    assert e.detail == {"reason": "BeamDump", "caused_by": "LHC"}
    assert timeline.stop_reason_events(r, c, at(200), at(500)) == []


def test_new_run_number():
    s = segs([(0, 498010), (100, 498010), (700, 498011)])
    (e,) = timeline.run_events(s, at(0), at(800))
    assert e.time == at(700) and e.text == "Run number 498010 -> 498011"


def test_counts_per_kind():
    ev = [Event(at(0), "state", "a"), Event(at(1), "state", "b"), Event(at(2), "beam", "c")]
    assert timeline.counts(ev) == {"beam": 1, "state": 2}


def test_cap_keeps_the_earliest_events():
    ev = [Event(at(s), "state", str(s)) for s in (30, 10, 20)]
    kept, left = timeline.cap(ev, 2)
    assert [e.text for e in kept] == ["10", "20"] and left == 1
    assert timeline.cap(ev)[1] == 0


def test_event_reply_has_both_zones():
    d = timeline.as_dict(Event(at(135), "stop_reason", "x", {"reason": "BeamDump"}))
    assert d["time"] == {"cern_local": "2025-05-15 06:02:15 CEST", "utc": "2025-05-15 04:02:15 UTC"}
    assert d["kind"] == "stop_reason" and d["reason"] == "BeamDump"


def test_error_details_do_not_overwrite_the_event_text():
    """Found on E1: the reason's own "text" replaced the event text in the reply."""
    (e,) = timeline.error_events(segs([(0, []), (60, [[CAL]])]), at(0), at(100), "RootController")
    d = timeline.as_dict(e)
    assert d["text"] == f"RootController error reported: {CAL}" and d["message"] == "app in error"
    assert list(d)[-3:] == ["time", "kind", "text"]


def test_conclusion_names_the_longest_step_and_the_recorded_reason():
    s = segs([(0, "RUNNING"), (100, "SFOSTOPPED"), (130, "GTHSTOPPED"), (1072, "CONNECTED")])
    ev = timeline.state_events(s, at(0), at(1100)) + timeline.stop_reason_events(
        segs([(90, [["BeamDump"]])]), segs([(90, [["LHC"]])]), at(0), at(1100))
    text = timeline.conclusion(ev, "ATLAS", "between A and B")
    assert text.startswith("ATLAS between A and B: 4 events (3 state, 1 stop reason)")
    assert "Longest stop step: GTHSTOPPED held 942.0 s from 2025-05-15 06:02:10 CEST." in text
    assert "BeamDump (caused by LHC)" in text and "does not show what caused what" in text
    assert timeline.conclusion([], "ATLAS", "between A and B") == "No recorded changes between A and B."


def test_idle_state_is_not_the_longest_step():
    """Found on E1: NONE held 1010 s at the end of the window was named instead of GTHSTOPPED."""
    s = segs([(0, "RUNNING"), (100, "GTHSTOPPED"), (1044, "CONNECTED"), (1100, "NONE"),
              (3000, "NONE")])
    text = timeline.conclusion(timeline.state_events(s, at(0), at(3000)), "ATLAS", "w")
    assert "Longest stop step: GTHSTOPPED held 944.0 s" in text and "NONE held" not in text
    no_stop = timeline.state_events(segs([(0, "NONE"), (100, "INITIAL")]), at(0), at(500))
    assert "Longest" not in timeline.conclusion(no_stop, "ATLAS", "w")


def test_error_eov_is_unknown_not_cleared():
    """ISS-002: controller crash (None EOV) must never emit 'error cleared'."""
    s = segs([(0, []), (60, [[LAR]]), (90, None), (150, [[LAR]])])
    ev = timeline.error_events(s, at(0), at(200), "RC")
    assert not any("cleared" in e.text for e in ev)
    eov = [e for e in ev if e.time == at(90)][0]
    assert "no longer published" in eov.text and eov.detail["unknown"] is True
    repub = [e for e in ev if e.time == at(150)][0]
    assert "unknown before" in repub.text and repub.detail["unknown_before"] is True


def test_fault_run_beam_eov_recovery_and_stale_state_cap():
    """ISS-016: None->False is not 'cleared'; run EOV recovery not new run; stale tail capped."""
    fev = timeline.fault_events(segs([(0, None), (60, False)]), at(0), at(100), "RC")
    assert len(fev) == 1 and "cleared" not in fev[0].text and "unknown before" in fev[0].text

    rev = timeline.run_events(segs([(0, 498011), (60, None), (120, 498011), (200, 498012)]),
                              at(0), at(300))
    assert len(rev) == 1 and rev[0].text == "Run number 498011 -> 498012"

    bev = timeline.beam_events(segs([(0, None), (60, "STABLE BEAMS")]), at(0), at(100))
    assert "None ->" not in bev[0].text and "unknown before" in bev[0].text

    sev = timeline.state_events(segs([(0, "RUNNING"), (50, None), (100, "CONNECTED")]),
                                at(0), at(1000))
    assert "held_seconds" not in sev[0].detail
    assert sev[1].detail["held_seconds"] == 300.0 and "held_to_end" not in sev[1].detail


def test_secondary_timeline_parsing_fixes():
    """ISS-035: scalar flat(), colon+digit REASON, empty stop_reason skipped, ends before starts."""
    assert timeline.flat("BeamDump") == ["BeamDump"]
    assert timeline.flat(123) == ["123"]
    d = timeline.reason("DF.TopMIG-IS:HLT: crashed (ERR1)")
    assert d == {"child": "DF.TopMIG-IS:HLT", "text": "crashed", "code": "ERR1"}
    assert timeline.stop_reason_events(segs([(50, [])]), segs([]), at(0), at(100)) == []
    ev = timeline.ordered([Event(at(10), "rate", "L1 rate 0 Hz starts"),
                           Event(at(10), "rate", "L1 rate dip ends")])
    assert ev[0].text.endswith("ends")
