"""Record one scene: our partition in one known state, every request the DAQ-1 tools can make,
in one short burst, into bench/cassettes/<scene>.json (Stage 4, step 3; plan/stage4-step3-design.md).

    uv run python record.py --scene running --partition mytest_daq1
Needs the Webis tunnel (WEBIS_URL). Recordings are gitignored: they hold names from IS.
"""

import argparse
import pathlib
import re
import time

HERE = pathlib.Path(__file__).resolve().parent
CASSETTES = HERE / "bench" / "cassettes"
SCENE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def scene_path(scene: str, folder: pathlib.Path = CASSETTES) -> pathlib.Path:
    """bench/cassettes/<scene>.json; a scene name is short, lower case, no path."""
    if not SCENE.match(scene):
        raise ValueError(f"bad scene name {scene!r}: use a-z, 0-9, _ and -")
    return folder / f"{scene}.json"


def fresh(path: pathlib.Path, force: bool = False) -> None:
    """A recording must start from no file: VCR.py would replay an existing one instead of
    recording. Refuse unless `force`, which deletes it first."""
    if path.exists():
        if not force:
            raise FileExistsError(f"{path.name} exists; use --force to record it again")
        path.unlink()


# Tools that take only a partition: each is called once for the scene's partition.
PARTITION_TOOLS = ("get_run_state", "get_run_info", "get_partition_overview", "get_run_timing",
                   "get_event_counters", "get_trigger_config", "get_data_quality",
                   "get_beam_status", "list_is_servers")
# Tools whose arguments come from what IS holds; walked by explore() below.
EXPLORE_TOOLS = ("list_is_objects", "read_is_object")
BEAM_PARTITION = "initial"            # get_beam_status's default: the beam lives in initial


def tool_plan(partition: str) -> list[tuple[str, dict]]:
    """The fixed tool calls of a scene, in order."""
    plan = [("list_partitions", {}), ("list_partitions", {"include_states": True})]
    plan += [(t, {"partition": partition}) for t in PARTITION_TOOLS]
    if partition != BEAM_PARTITION:
        plan.append(("get_beam_status", {"partition": BEAM_PARTITION}))
    return plan


async def run_calls(client, calls: list[tuple[str, dict]]) -> list[dict]:
    """Call each tool through the DAQ-1 MCP server; keep what it answered (also when it says
    the data is unavailable: that is part of the scene)."""
    out = []
    for tool, args in calls:
        t0 = time.monotonic()
        r = await client.call_tool(tool, args, raise_on_error=False)
        out.append({"tool": tool, "args": args, "result": r.structured_content,
                    "error": bool(getattr(r, "is_error", False)),
                    "seconds": round(time.monotonic() - t0, 3)})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True, help="name, e.g. running, stopped, down, fault")
    ap.add_argument("--partition", required=True, help="our partition, e.g. mytest_daq1")
    ap.add_argument("--force", action="store_true", help="record again over an existing scene")
    return ap.parse_args(argv)


if __name__ == "__main__":
    main()
