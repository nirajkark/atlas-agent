"""Unit tests for `tdaq_is_archive.validation`."""

from __future__ import annotations

from tdaq_is_archive import pbeast, validation


def test_resolve_partition_is_case_insensitive_caches_and_suggests_typos(monkeypatch):
    calls = {"n": 0}

    def fake_parts():
        calls["n"] += 1
        return ["ATLAS", "initial", "OLC"]

    monkeypatch.setattr(pbeast, "partitions", fake_parts)

    part, err = validation.resolve_partition("atlas")
    assert part == "ATLAS" and err is None
    part2, err2 = validation.resolve_partition("INITIAL")
    assert part2 == "initial" and err2 is None
    part_poss, err_poss = validation.resolve_partition("ATLAS's")
    assert part_poss == "ATLAS" and err_poss is None
    assert calls["n"] == 1  # cached!

    # Typo stays strictly unavailable (`available=False`), while attaching suggestions
    typo, err_typo = validation.resolve_partition("ATLSA")
    assert typo is None
    assert err_typo is not None
    assert err_typo["available"] is False and err_typo["reason"] == "invalid_partition"
    assert err_typo["suggestions"] == ["ATLAS"]

    bad, err3 = validation.resolve_partition("4")
    assert bad is None and err3["reason"] == "invalid_partition"
    assert err3["available_partitions"] == ["ATLAS", "initial", "OLC"]

    empty, err4 = validation.resolve_partition("")
    assert empty is None and err4["reason"] == "partition_required"


def test_resolve_class_is_case_insensitive_and_suggests_typos(monkeypatch):
    monkeypatch.setattr(pbeast, "classes", lambda p: ["RCStateInfo", "RunParams", "HLTSV"])

    cls, err = validation.resolve_class("ATLAS", "rcstateinfo")
    assert cls == "RCStateInfo" and err is None

    typo, err_typo = validation.resolve_class("ATLAS", "RunParam")
    assert typo is None
    assert err_typo["available"] is False and err_typo["reason"] == "invalid_class"
    assert err_typo["suggestions"] == ["RunParams"]

    bad, err2 = validation.resolve_class("ATLAS", "NoSuchClass")
    assert bad is None and err2["reason"] == "invalid_class"
    assert err2["available_classes"] == ["RCStateInfo", "RunParams", "HLTSV"]
