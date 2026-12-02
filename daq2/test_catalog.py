import catalog
import pbeast


def test_every_entry_is_a_valid_series_name():
    for cls, attr, obj in catalog.SERIES.values():
        assert pbeast.series_id("ATLAS", cls, attr, obj).startswith("ATLAS.")


def test_ready4physics_is_known():
    assert catalog.SERIES["ready4physics"][0] == "Ready4PhysicsInfo"


def test_every_rate_is_a_known_series_with_a_unit():
    assert set(catalog.RATES) <= set(catalog.SERIES) and all(catalog.RATES.values())
