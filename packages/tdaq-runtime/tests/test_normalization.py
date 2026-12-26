"""Tests for `tdaq_runtime.core.normalization`: Unicode cleanup, possessives, and edit distance."""

from __future__ import annotations

from tdaq_runtime.core import normalization


def test_unicode_cleanup_and_strip_possessive():
    assert normalization.clean_unicode_whitespace(" \u00a0ATLAS\u200b\u202f ") == "ATLAS"
    assert normalization.clean_unicode_apostrophes("ATLAS\u2019s") == "ATLAS's"
    assert normalization.strip_possessive("ATLAS's") == "ATLAS"
    assert normalization.strip_possessive("ATLAS'S") == "ATLAS"
    assert normalization.strip_possessive("ATLAS\u2019s") == "ATLAS"
    assert normalization.strip_possessive(" \u00a0ATLAS\u2019s\u200b ") == "ATLAS"
    assert normalization.normalize_name("initial") == "initial"


def test_edit_distance_basic_cases():
    assert normalization.edit_distance("atlas", "atlas") == 0
    assert normalization.edit_distance("", "abc") == 3
    assert normalization.edit_distance("abc", "") == 3
    assert normalization.edit_distance("atls", "atlas") == 1
    assert normalization.edit_distance("kitten", "sitting") == 3


def test_closest_matches_respects_distance_and_short_input_guard():
    cands = ["initial", "ATLAS", "OLC", "p1"]
    assert normalization.closest_matches("ATLASs", cands) == ["ATLAS"]
    assert normalization.closest_matches("ATLS", cands) == ["ATLAS"]
    assert normalization.closest_matches("atls", cands) == ["ATLAS"]
    assert normalization.closest_matches("ATLAS's", cands) == []  # exact match after strip (dist 0)
    assert normalization.closest_matches("OLX", cands) == ["OLC"]
    # Short inputs and noisy 3-letter words must not produce false matches
    assert normalization.closest_matches("4", cands) == []
    assert normalization.closest_matches("12", cands) == []
    assert normalization.closest_matches("one", cands) == []
