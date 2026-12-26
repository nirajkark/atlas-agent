"""Tests for `tdaq_is_live.aliases` and `tdaq_is_live.validation`."""

from __future__ import annotations

from tdaq_is_live import aliases, validation, webis


def test_aliases_resolve_documented_is_shorthands_case_insensitively():
    assert aliases.resolve_server_alias("RC") == "RunCtrl"
    assert aliases.resolve_server_alias("runcntrl") == "RunCtrl"
    assert aliases.resolve_server_alias("RP") == "RunParams"
    assert aliases.resolve_server_alias("DF") == "DF"

    assert aliases.resolve_object_alias("RunParams", "lb") == "LumiBlock"
    assert aliases.resolve_object_alias("RP", "RP") == "RunParams"
    assert aliases.resolve_object_alias("RunParams", "R4P") == "Ready4Physics"
    assert aliases.resolve_object_alias("RunCtrl", "LB") == "LB"


def test_resolve_partition_is_case_insensitive_and_rejects_unknown(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])

    part, err = validation.resolve_partition("atlas")
    assert part == "ATLAS" and err is None

    part, err = validation.resolve_partition("INITIAL")
    assert part == "initial" and err is None

    part, err = validation.resolve_partition("")
    assert part is None and err is not None
    assert err["reason"] == "partition_required"
    assert err["available_partitions"] == ["initial", "ATLAS"]

    part, err = validation.resolve_partition("4")
    assert part is None and err is not None
    assert err["reason"] == "partition_not_in_is"
    assert err["available"] is False
    assert "running" not in err
    assert err["available_partitions"] == ["initial", "ATLAS"]
    assert "suggestions" not in err


def test_resolve_partition_normalizes_possessives_and_guards_typos(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS", "OLC"])

    for possessive in ("ATLAS's", "ATLAS\u2019s", "  atlas's  "):
        part, err = validation.resolve_partition(possessive)
        assert part == "ATLAS" and err is None

    for typo in ("ATLASs", "ATLS", "atls"):
        part, err = validation.resolve_partition(typo)
        assert part is None and err is not None
        assert err["available"] is False
        assert "running" not in err
        assert err["reason"] == "possible_typo"
        assert err["suggestions"] == ["ATLAS"]
        assert "Did you mean ATLAS?" in err["detail"]
        assert err["available_partitions"] == ["initial", "ATLAS", "OLC"]

    # Tiny inputs must not falsely suggest short partition names like OLC
    part, err = validation.resolve_partition("4")
    assert part is None and err is not None
    assert err["available"] is False
    assert err["reason"] == "partition_not_in_is"
    assert "suggestions" not in err


def test_resolve_server_applies_aliases_and_matches_case_insensitively(monkeypatch):
    monkeypatch.setattr(
        webis,
        "list_servers",
        lambda p: [{"name": "RunCtrl", "host": "h1"}, {"name": "RunParams", "host": "h2"}],
    )

    for raw in ("runctrl", "RC", "runcntrl"):
        srv, err = validation.resolve_server("ATLAS", raw)
        assert srv == "RunCtrl" and err is None

    srv, err = validation.resolve_server("ATLAS", "rp")
    assert srv == "RunParams" and err is None

    srv, err = validation.resolve_server("ATLAS", "")
    assert srv is None and err is not None
    assert err["reason"] == "server_required"
    assert err["available_servers"] == ["RunCtrl", "RunParams"]

    srv, err = validation.resolve_server("ATLAS", "NoSuchServer")
    assert srv is None and err is not None
    assert err["reason"] == "invalid_server"
    assert err["available_servers"] == ["RunCtrl", "RunParams"]


def test_validate_object_name_strips_prefix_applies_aliases_and_rejects_placeholders():
    obj, err = validation.validate_object_name("RunCtrl.RootController", "RunCtrl")
    assert obj == "RootController" and err is None

    obj, err = validation.validate_object_name("RunParams.LB", "RunParams")
    assert obj == "LumiBlock" and err is None

    obj, err = validation.validate_object_name("rp", "RunParams")
    assert obj == "RunParams" and err is None

    obj, err = validation.validate_object_name("dummy", "RunCtrl")
    assert obj is None and err is not None and err["reason"] == "invalid_object_name"

    obj, err = validation.validate_object_name("RunCtrl.", "RunCtrl")
    assert obj is None and err is not None and err["reason"] == "object_name_required"

    obj, err = validation.validate_object_name("RunCtrl.dummy", "RunCtrl")
    assert obj is None and err is not None and err["reason"] == "invalid_object_name"
