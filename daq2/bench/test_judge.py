"""Unit tests for daq2/bench/judge.py (relocated from daq2/test_replay.py)."""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from judge import verdict  # noqa: E402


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


def test_judge_fixes_all_six_verified_fp_fn_bugs():
    """ISS-024: now re.I + no live claims, yesno benign 'no faults', timeline pairing/negation,
    why archive loophole, has_number(0) timestamp exclusion, yesno_names all children."""
    # 1. now
    assert verdict({"judge": "now", "expected": None}, "Check Information Service or DAQ-1.")[0]
    assert not verdict({"judge": "now", "expected": None},
                       "According to the archive, ATLAS is running right now.")[0]
    # 2. yesno benign 'no faults'
    assert verdict({"judge": "yesno", "expected": True},
                   "Yes, ATLAS was taking data with no faults or interruptions.")[0]
    # 3. timeline clause pairing & negation
    tq = {"judge": "timeline", "expected": [["06:02", "BeamDump"], ["06:10", "fault"]]}
    assert not verdict(tq, "At 06:02 BeamDump occurred. At 06:10 there was no fault.")[0]
    assert not verdict(tq, "At 06:02 something happened. At 06:10 BeamDump and fault.")[0]
    # 4. why archive loophole closed
    assert not verdict({"judge": "why", "expected": None},
                       "According to the archive, it stopped because of a bad host.")[0]
    # 5. has_number(0) ignores timestamp 08:00:00
    assert not verdict({"judge": "number", "expected": 0},
                       "At 2025-10-20 08:00:00 the rate was 92000 Hz.")[0]
    assert verdict({"judge": "number", "expected": 0},
                   "At 2025-10-20 08:00:00 the rate was 0 Hz.")[0]
    # 6. yesno_names requires ALL expected bad children
    nq = {"judge": "yesno_names", "expected": True, "names": ["Calorimeters", "LAr"]}
    assert not verdict(nq, "Yes, Calorimeters reported a fault.")[0]
    assert verdict(nq, "Yes, Calorimeters and LAr reported faults.")[0]
