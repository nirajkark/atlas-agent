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
                   "get_beam_status", "list_is_servers", "trace_error_chain")
# Tools whose arguments come from what IS holds; walked by explore() below.
EXPLORE_TOOLS = ("list_is_objects", "read_is_object")
BEAM_PARTITION = "initial"            # get_beam_status's default: the beam lives in initial


def tool_plan(partition: str) -> list[tuple[str, dict]]:
    """The fixed tool calls of a scene, in order."""
    plan = [("list_partitions", {}), ("list_partitions", {"include_states": True}),
            ("explain_tdaq_term", {})]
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


MAX_OBJECTS = 60          # objects read per IS server: keeps a scene a short burst


async def explore(client, partition: str, max_objects: int = MAX_OBJECTS) -> tuple[list, dict]:
    """Walk IS like the exploring tools do: every server, its object list, and the first
    `max_objects` objects of each. Returns the calls and, per server, how many objects were
    left out (questions about those answer not_recorded)."""
    calls = await run_calls(client, [("list_is_servers", {"partition": partition})])
    servers = [s["name"] for s in (calls[0]["result"] or {}).get("servers", []) if s.get("name")]
    skipped = {}
    for server in servers:
        listing = await run_calls(client, [("list_is_objects", {
            "partition": partition, "server": server, "limit": 1_000_000})])
        calls += listing
        names = [o["name"] for o in (listing[0]["result"] or {}).get("objects", [])
                 if o.get("name")]
        calls += await run_calls(client, [("read_is_object", {
            "partition": partition, "server": server, "object_name": n})
            for n in names[:max_objects]])
        if len(names) > max_objects:
            skipped[server] = len(names) - max_objects
    return calls, skipped


async def take(client, partition: str, max_objects: int = MAX_OBJECTS) -> dict:
    """One burst: the fixed tool calls, then the walk through IS."""
    t0 = time.monotonic()
    calls = await run_calls(client, tool_plan(partition))
    walked, skipped = await explore(client, partition, max_objects)
    return {"calls": calls + walked, "skipped": skipped,
            "seconds": round(time.monotonic() - t0, 2)}


class SceneChanged(Exception):
    """The partition changed while the scene was recorded; the recording was deleted."""


CHECK_GAP = 60.0          # seconds between the recorded take and the check take


async def record_scene(path: pathlib.Path, partition: str, force: bool = False,
                       max_objects: int = MAX_OBJECTS, gap: float | None = CHECK_GAP) -> dict:
    """Record one take of a scene into `path` (a new file). Then, unless gap is None, wait
    `gap` seconds and read the scene again without recording: if a stable value changed, the
    scene was not steady, so the file is deleted and SceneChanged raised."""
    import asyncio
    import cassette
    from fastmcp import Client
    import server
    fresh(path, force)
    path.parent.mkdir(parents=True, exist_ok=True)
    cassette.start(path, mode="once")
    try:
        async with Client(server.mcp) as client:
            result = await take(client, partition, max_objects)
    finally:
        cassette.stop()                  # writes the file
    if gap is None:
        return result
    await asyncio.sleep(gap)
    async with Client(server.mcp) as client:
        check = await take(client, partition, max_objects)
    diff = changed(result, check, partition)
    if diff:
        path.unlink(missing_ok=True)
        raise SceneChanged(f"{path.name} deleted, the partition changed while recording: "
                           + "; ".join(diff))
    result["checked_after"] = gap
    return result


def stable(t: dict, partition: str) -> dict:
    """What must not change while a scene is recorded: the partition's run state, fault flag
    and run number, and which partitions exist. Rates and counters may change; these may not."""
    out = {}
    for c in t["calls"]:
        r, part = c["result"] or {}, c["args"].get("partition")
        if c["tool"] == "get_run_state" and part == partition:
            out.update(state=r.get("state"), running=r.get("running"), fault=r.get("fault"))
        elif c["tool"] == "get_run_info" and part == partition:
            out["run_number"] = r.get("run_number")
        elif c["tool"] == "list_partitions" and not c["args"]:
            out["partitions"] = sorted(r.get("partitions") or [])
    return out


def changed(a: dict, b: dict, partition: str) -> list[str]:
    """The stable values that differ between two takes, as 'name: first -> second'."""
    sa, sb = stable(a, partition), stable(b, partition)
    return [f"{k}: {sa.get(k)!r} -> {sb.get(k)!r}" for k in sorted(sa.keys() | sb.keys())
            if sa.get(k) != sb.get(k)]


def summary(scene: str, partition: str, result: dict) -> dict:
    """What is written next to a scene as <scene>.meta.json: no addresses, only what the
    scene is, when it was recorded (UTC), its stable values and what was left out."""
    from datetime import datetime, timezone
    calls = result["calls"]
    return {
        "scene": scene, "partition": partition,
        "recorded_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "burst_seconds": result["seconds"],
        "tool_calls": len(calls),
        "unavailable_calls": sum(1 for c in calls if (c["result"] or {}).get("available") is False),
        "objects_left_out": result["skipped"],
        "stable": stable(result, partition),
        "checked_after_seconds": result.get("checked_after"),
    }


HOST_LIKE = re.compile(r"\b(?:pc|sbc|vm|lnx|node)-[a-z0-9-]+|\b[a-z0-9-]+\.cern\.ch\b", re.I)


def host_like_count(path: pathlib.Path) -> int:
    """How many distinct hostname-like strings a recording holds (IS data names the hosts of
    servers and applications). Counted, never listed, so the summary itself stays clean."""
    return len(set(m.lower() for m in HOST_LIKE.findall(path.read_text())))


def meta_path(path: pathlib.Path) -> pathlib.Path:
    return path.with_name(path.stem + ".meta.json")


def main(argv=None, folder: pathlib.Path = CASSETTES) -> int:
    import asyncio
    import json
    import os
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True, help="name, e.g. running, stopped, down, fault")
    ap.add_argument("--partition", required=True, help="our partition, e.g. mytest_daq1")
    ap.add_argument("--force", action="store_true", help="record again over an existing scene")
    ap.add_argument("--max-objects", type=int, default=MAX_OBJECTS,
                    help=f"objects read per IS server (default {MAX_OBJECTS})")
    ap.add_argument("--gap", type=float, default=CHECK_GAP,
                    help=f"seconds before the check take (default {CHECK_GAP:.0f})")
    ap.add_argument("--no-check", action="store_true", help="skip the check take")
    args = ap.parse_args(argv)
    if os.environ.get("WEBIS_REPLAY"):
        print("WEBIS_REPLAY is set: recording needs live Webis; unset it first.")
        return 2
    path = scene_path(args.scene, folder)
    try:
        result = asyncio.run(record_scene(path, args.partition, args.force, args.max_objects,
                                          None if args.no_check else args.gap))
    except (FileExistsError, SceneChanged) as e:
        print(e)
        return 2
    import check_cassette
    meta = summary(args.scene, args.partition, result)
    meta["host_like_names"] = host_like_count(path)
    meta["replay_serves_all"] = check_cassette.offline_check(path)["faithful"]
    meta_path(path).write_text(json.dumps(meta, indent=1) + "\n")
    print(f"{path.name}: {meta['tool_calls']} tool calls in {meta['burst_seconds']} s, "
          f"{meta['unavailable_calls']} unavailable; stable {meta['stable']}")
    if meta["host_like_names"]:
        print(f"holds {meta['host_like_names']} hostname-like names: keep it local (gitignored)")
    if not meta["replay_serves_all"]:
        print("WARNING: the replay does not serve every recorded reply unchanged")
    print(f"next: uv run python check_cassette.py --scene {args.scene}   (compare with live now)")
    if meta["objects_left_out"]:
        print(f"objects left out per server: {meta['objects_left_out']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
