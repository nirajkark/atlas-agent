import catalog
import pbeast


def test_every_entry_is_a_valid_series_name():
    for cls, attr, obj in catalog.SERIES.values():
        assert pbeast.series_id("ATLAS", cls, attr, obj).startswith("ATLAS.")
