"""Tests for Uniform Provenance Envelope v1.0."""

import pytest
from pydantic import ValidationError

from tdaq_contracts import (
    Caveat,
    Instant,
    ProvenanceEnvelope,
    UnansweredItem,
    VocabularyId,
    check_envelope,
)


def test_valid_live_envelope_preserves_extra_fields():
    payload = {
        "available": True,
        "tier": 1,
        "vocabulary": "rc.fsm",
        "time": {"cern_local": "2025-10-20 08:00:00 CEST", "utc": "2025-10-20 06:00:00 UTC"},
        "source": "http://webis/info/current/ATLAS/RunCtrl.RootController",
        "state": "RUNNING",
        "running": True,
        "fault": False,
        "run_number": 497727,
    }
    env = check_envelope(payload)
    assert isinstance(env, ProvenanceEnvelope)
    assert env.schema_version == "1.0"
    assert env.available is True
    assert env.tier == 1
    assert env.vocabulary is VocabularyId.RC_FSM
    assert env.time == Instant(
        cern_local="2025-10-20 08:00:00 CEST",
        utc="2025-10-20 06:00:00 UTC",
    )
    assert env.caveats == []
    assert env.not_answered == []
    assert env.model_extra == {
        "state": "RUNNING",
        "running": True,
        "fault": False,
        "run_number": 497727,
    }
    dumped = env.model_dump()
    assert dumped["state"] == "RUNNING"
    assert dumped["run_number"] == 497727


def test_valid_archive_envelope_with_caveats_and_not_answered():
    payload = {
        "available": True,
        "tier": 2,
        "vocabulary": VocabularyId.RC_FSM,
        "basis": "same value archived before and after",
        "source": ["pbeast://series/a", "pbeast://series/b"],
        "series": {"state": "ATLAS.RCStateInfo.state.RunCtrl.RootController"},
        "caveats": [
            {"kind": "truncated", "why": "capped at 100 transitions"},
        ],
        "not_answered": [
            {"question": "Why did ATLAS stop?", "why": "P-BEAST does not archive operator commands or causes"},
        ],
        "unknowns": ["operator_reason"],
        "transitions": [{"from_state": "RUNNING", "to_state": "CONNECTED"}],
    }
    env = check_envelope(payload)
    assert env.tier == 2
    assert env.caveats == [Caveat(kind="truncated", why="capped at 100 transitions")]
    assert env.not_answered == [
        UnansweredItem(
            question="Why did ATLAS stop?",
            why="P-BEAST does not archive operator commands or causes",
        )
    ]
    assert env.unknowns == ["operator_reason"]
    assert env.model_extra == {"transitions": [{"from_state": "RUNNING", "to_state": "CONNECTED"}]}


def test_valid_unavailable_envelope_with_reason():
    env = check_envelope({
        "available": False,
        "tier": 1,
        "reason": "partition_not_found",
        "detail": "Partition FOO is not published on Webis",
    })
    assert env.available is False
    assert env.reason == "partition_not_found"


@pytest.mark.parametrize("bad_reason", [None, "", "   "])
def test_unavailable_envelope_requires_non_empty_reason(bad_reason):
    payload = {"available": False}
    if bad_reason is not None:
        payload["reason"] = bad_reason
    with pytest.raises(ValidationError, match="reason"):
        check_envelope(payload)


def test_invalid_tier_or_vocabulary_rejected():
    with pytest.raises(ValidationError):
        check_envelope({"available": True, "tier": 4})
    with pytest.raises(ValidationError):
        check_envelope({"available": True, "vocabulary": "unknown.vocab"})
