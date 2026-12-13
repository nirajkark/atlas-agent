"""Compare a recorded scene with live Webis, request by request (Stage 4, step 3).

    uv run python check_cassette.py --scene running [-n 50] [--seed 1]
Run right after record.py, with the partition still in the same state and the Webis tunnel
open. Read-only. IS values that change by nature (counters, rates, update times) are reported
as "moved"; a different structure, HTTP status or stable value (run state, fault, run number)
is a real difference. DAQ-2's counterpart is daq2/check_replay.py.
"""

import json
import pathlib
from urllib.parse import urlsplit


def interactions(path: pathlib.Path) -> list[dict]:
    """The recorded requests of a cassette: path with query, HTTP status and JSON body
    (None if the body was not JSON)."""
    out = []
    for i in json.loads(pathlib.Path(path).read_text())["interactions"]:
        parts = urlsplit(i["request"]["uri"])
        body = i["response"]["body"].get("string", "")
        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            data = None
        out.append({"path": parts.path, "query": parts.query,
                    "status": i["response"]["status"]["code"], "body": data})
    return out
