from errors import PBeastError


def test_error_dict_has_reason_and_no_value():
    r = PBeastError("not_found", "no such class", "http://x").as_dict()
    assert r == {"available": False, "reason": "not_found", "detail": "no such class",
                 "source": "http://x"}


def test_source_is_optional():
    assert "source" not in PBeastError("bad_time", "x").as_dict()
