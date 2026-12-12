import catalog
import pbeast


def test_every_entry_is_a_valid_series_name():
    for cls, attr, obj in catalog.SERIES.values():
        assert pbeast.series_id("ATLAS", cls, attr, obj).startswith("ATLAS.")


def test_ready4physics_is_known():
    assert catalog.SERIES["ready4physics"][0] == "Ready4PhysicsInfo"


def test_every_rate_is_a_known_series_with_a_unit():
    assert set(catalog.RATES) <= set(catalog.SERIES) and all(catalog.RATES.values())


def test_run_control_series_follow_the_partitions_root_controller():
    assert catalog.series("rc_state", "ATLAS") == catalog.SERIES["rc_state"]
    assert catalog.series("rc_state", "initial")[2] == "RunCtrl.DefaultRootController"
    assert catalog.series("rc_fault", "initial") == catalog.run_control("initial", "fault")
    assert catalog.series("l1_rate", "initial") == catalog.SERIES["l1_rate"]
