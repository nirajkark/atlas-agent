"""Tests for tdaq_common.glossary (upgrade-plan.md A8)."""

from tdaq_common import glossary, provenance


def test_glossary_lists_all_terms_when_empty():
    r = glossary.lookup("")
    assert r["available"] is True
    assert "running" in r["terms"] and "fault" in r["terms"] and "live_fraction" in r["terms"]
    provenance.check(r)


def test_glossary_resolves_canonical_aliases_and_normalization():
    r1 = glossary.lookup("Running")
    assert r1["available"] is True and r1["term"] == "running"
    assert "run_control" in r1["meanings"] and "pmg" in r1["meanings"]
    provenance.check(r1)

    r2 = glossary.lookup("beam-dump")
    assert r2["available"] is True and r2["term"] == "beam_dump"

    r3 = glossary.lookup("0xFFFFFFFF")
    assert r3["available"] is True and r3["term"] == "l1id_unset"


def test_glossary_unknown_term_returns_available_false():
    r = glossary.lookup("nonexistent_tdaq_xyz")
    assert r["available"] is False and r["reason"] == "unknown_term"
    assert "running" in r["known_terms"]
    provenance.check(r)
