"""SIMULATED P-BEAST for demos without network access. ALL DATA HERE IS INVENTED.

    uv run python sim_pbeast.py            # http://127.0.0.1:8090
    PBEAST_URL=http://127.0.0.1:8090 uv run python agent.py -v
Partition SIM_ATLAS, 20 Oct 2025: CONNECTED until 08:16:30 CEST, RUNNING until 08:50, then
unpublished. Never present its output as ATLAS data.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

T0 = 1760940000           # 2025-10-20 08:00:00 CEST
HELD = [(T0 - 3600, T0 + 989, "CONNECTED"), (T0 + 990, T0 + 3000, "RUNNING")]
EOV = T0 + 3010
SID = "SIM_ATLAS.RCStateInfo.state.RunCtrl.RootController"


def read_series(sid: str, start: int, end: int) -> list:
    """Same shape as the real server: two points per held value, null = end of validity."""
    if sid != SID:
        return []
    pts = []
    for a, b, v in HELD:
        if b >= start and a <= end:
            pts += [[a * 1000, v]] + ([[b * 1000, v]] if b <= end else [])
    if start <= EOV <= end:
        pts.append([EOV * 1000, None])
    return [{"label": "RunCtrl.RootController", "isString": True, "tags": {}, "datapoints": pts}] \
        if pts else []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        u, q = urlparse(self.path), {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        method = u.path.rsplit("/", 1)[-1]
        body = {"health": {"healthy": True, "servers": [{"name": "SIMULATED"}]},
                "getPartitionNames": {"list": ["SIM_ATLAS"]},
                "getClassNames": {"list": ["RCStateInfo"]},
                "getAttributeNames": {"list": ["state"]},
                "getObjectNames": {"list": ["RunCtrl.RootController"]}}.get(method)
        if method == "readSeries":
            body = read_series(q["id"], int(q["from"]), int(q["to"]))
        data = json.dumps(body).encode()
        self.send_response(200 if body is not None else 400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("SIMULATED P-BEAST on http://127.0.0.1:8090 (invented data)")
    HTTPServer(("127.0.0.1", 8090), Handler).serve_forever()
