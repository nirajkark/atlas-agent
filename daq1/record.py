"""Record one scene: our partition in one known state, every request the DAQ-1 tools can make,
in one short burst, into bench/cassettes/<scene>.json (Stage 4, step 3; plan/stage4-step3-design.md).

    uv run python record.py --scene running --partition mytest_daq1
Needs the Webis tunnel (WEBIS_URL). Recordings are gitignored: they hold names from IS.
"""

import argparse
import pathlib
import re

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


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True, help="name, e.g. running, stopped, down, fault")
    ap.add_argument("--partition", required=True, help="our partition, e.g. mytest_daq1")
    ap.add_argument("--force", action="store_true", help="record again over an existing scene")
    return ap.parse_args(argv)


if __name__ == "__main__":
    main()
