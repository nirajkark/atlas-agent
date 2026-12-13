import pytest

import record


def test_scene_path_and_names(tmp_path):
    assert record.scene_path("running", tmp_path) == tmp_path / "running.json"
    for bad in ("../x", "Running", "a/b", "", "x" * 50):
        with pytest.raises(ValueError):
            record.scene_path(bad, tmp_path)


def test_an_existing_scene_is_not_recorded_over_without_force(tmp_path):
    p = tmp_path / "running.json"
    p.write_text("{}")
    with pytest.raises(FileExistsError):
        record.fresh(p)
    record.fresh(p, force=True)
    assert not p.exists()
