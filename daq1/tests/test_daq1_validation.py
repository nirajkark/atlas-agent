import validation
import webis


def test_resolve_partition_is_case_insensitive_and_rejects_unknown(monkeypatch):
    monkeypatch.setattr(webis, "list_partitions", lambda: ["initial", "ATLAS"])

    part, err = validation.resolve_partition("atlas")
    assert part == "ATLAS" and err is None

    part, err = validation.resolve_partition("INITIAL")
    assert part == "initial" and err is None

    part, err = validation.resolve_partition("")
    assert part is None and err["reason"] == "partition_required"
    assert err["available_partitions"] == ["initial", "ATLAS"]

    part, err = validation.resolve_partition("4")
    assert part is None and err["reason"] == "partition_not_in_is"
    assert err["available_partitions"] == ["initial", "ATLAS"]


def test_resolve_server_requires_explicit_server_and_matches_case_insensitively(monkeypatch):
    monkeypatch.setattr(
        webis,
        "list_servers",
        lambda p: [{"name": "RunCtrl", "host": "h1"}, {"name": "RunParams", "host": "h2"}],
    )

    srv, err = validation.resolve_server("ATLAS", "runctrl")
    assert srv == "RunCtrl" and err is None

    srv, err = validation.resolve_server("ATLAS", "")
    assert srv is None and err["reason"] == "server_required"
    assert err["available_servers"] == ["RunCtrl", "RunParams"]

    srv, err = validation.resolve_server("ATLAS", "NoSuchServer")
    assert srv is None and err["reason"] == "invalid_server"
    assert err["available_servers"] == ["RunCtrl", "RunParams"]


def test_validate_object_name_strips_server_prefix_and_rejects_placeholders():
    obj, err = validation.validate_object_name("RunCtrl.RootController", "RunCtrl")
    assert obj == "RootController" and err is None

    obj, err = validation.validate_object_name("dummy", "RunCtrl")
    assert obj is None and err["reason"] == "invalid_object_name"
