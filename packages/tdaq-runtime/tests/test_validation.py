"""Tests for `tdaq_runtime.core.validation`: placeholder rejection and case-insensitive matching."""

from __future__ import annotations

from tdaq_runtime.core import validation


def test_is_placeholder_catches_empty_angle_and_dummy_words():
    for bad in ("", "   ", "<partition>", "example", "DUMMY", "null", "N/A", "your_server", "..."):
        assert validation.is_placeholder(bad) is True
    for good in ("ATLAS", "initial", "RunCtrl.RootController", "L1CTTest"):
        assert validation.is_placeholder(good) is False


def test_validate_required_arg_rejects_empty_and_placeholders():
    for bad in ("", "   ", None, 42, "example", "dummy", "<partition>", "null", "N/A"):
        val, err = validation.validate_required_arg(bad, "partition")
        assert val is None and err is not None and err["available"] is False
    val, err = validation.validate_required_arg("  ATLAS  ", "partition")
    assert val == "ATLAS" and err is None


def test_plural_handles_sibilant_suffixes():
    assert validation._plural("partition") == "partitions"
    assert validation._plural("class") == "classes"
    assert validation._plural("box") == "boxes"
    assert validation._plural("branch") == "branches"
    assert validation._plural("hash") == "hashes"


def test_match_against_list_case_insensitive_ambiguous_and_truncated():
    real = ["ATLAS", "initial", "L1CTTest"]
    val, err = validation.match_against_list("atlas", real, "partition")
    assert val == "ATLAS" and err is None

    val, err = validation.match_against_list("ATLAS", real, "partition")
    assert val == "ATLAS" and err is None

    val, err = validation.match_against_list("", real, "partition")
    assert val is None and err is not None and err["reason"] == "partition_required"
    assert err["available_partitions"] == real

    val, err = validation.match_against_list("4", real, "partition")
    assert val is None and err is not None and err["reason"] == "invalid_partition"
    assert err["available_partitions"] == real

    val, err = validation.match_against_list("example", real, "partition", extra={"hint": "pick one"})
    assert val is None and err is not None
    assert "Refused placeholder" in err["detail"] and err["hint"] == "pick one"

    val, err = validation.match_against_list("foo", ["Foo", "FOO"], "server")
    assert val is None and err is not None and err["reason"] == "ambiguous_server"
    assert err["available_servers"] == ["Foo", "FOO"]

    many = [f"p{i}" for i in range(60)]
    val, err = validation.match_against_list("missing", many, "partition", max_shown=10)
    assert val is None and err is not None
    assert len(err["available_partitions"]) == 10
    assert err["total_available"] == 60 and err["truncated"] is True
