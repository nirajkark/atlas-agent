from datetime import datetime, timedelta, timezone

import pytest

import timeutil
from errors import PBeastError


def code(fn, *a, **k):
    with pytest.raises(PBeastError) as e:
        fn(*a, **k)
    return e.value.code


@pytest.mark.parametrize("name", ["CERN", "cern", " Geneva ", "Europe/Zurich"])
def test_cern_aliases(name):
    assert timeutil.zone(name).key == "Europe/Zurich"


@pytest.mark.parametrize("name", ["", "Mars/Base", "../etc/passwd"])
def test_unknown_zone_is_rejected(name):
    assert code(timeutil.zone, name) == "bad_timezone"
