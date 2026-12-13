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


def test_the_plan_covers_every_daq1_tool():
    import asyncio
    from fastmcp import Client
    import server

    async def names():
        async with Client(server.mcp) as c:
            return {t.name for t in await c.list_tools()}
    planned = {t for t, _ in record.tool_plan("mytest")} | set(record.EXPLORE_TOOLS)
    assert planned == asyncio.run(names())


def test_the_plan_also_reads_the_beam_from_initial():
    plan = record.tool_plan("mytest")
    assert ("get_beam_status", {"partition": "initial"}) in plan
    assert ("list_partitions", {"include_states": True}) in plan
    assert plan.count(("get_beam_status", {"partition": "initial"})) == 1
    assert record.tool_plan("initial").count(("get_beam_status", {"partition": "initial"})) == 1
