"""SIMULATED P-BEAST for demos without network access. ALL DATA HERE IS INVENTED.

    uv run python sim_pbeast.py            # http://127.0.0.1:8090
    PBEAST_URL=http://127.0.0.1:8090 uv run python agent.py -v
Partition SIM_ATLAS, 20 Oct 2025: CONNECTED until 08:16:30 CEST, RUNNING until 08:50, then
unpublished. Never present its output as ATLAS data.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

T0 = 1760940000           # 2025-10-20 08:00:00 CEST
HELD = [(T0 - 3600, T0 + 989, "CONNECTED"), (T0 + 990, T0 + 3000, "RUNNING")]
EOV = T0 + 3010
SID = "SIM_ATLAS.RCStateInfo.state.RunCtrl.RootController"
HEARTBEAT_SECONDS = 20


def read_series(sid: str, start: int, end: int, prev_seconds: int = 0,
                show_all_updates: bool = False) -> list:
    """Same shape as the real server: two points per held value (both ends whenever overlapping),
    prevInterval fallback, null = end of validity, and 20 s heartbeats for showAllUpdates."""
    if sid != SID:
        return []
    if show_all_updates:
        pts = []
        for a, b, v in HELD:
            if b < start or a > end:
                continue
            lo = max(a, start)
            hi = min(b, end)
            # Align to 20s heartbeat cadence from segment start.
            step = ((lo - a + HEARTBEAT_SECONDS - 1) // HEARTBEAT_SECONDS) * HEARTBEAT_SECONDS
            t = a + step
            while t <= hi:
                pts.append([t * 1000, v])
                t += HEARTBEAT_SECONDS
        return [{"label": "RunCtrl.RootController", "isString": True, "tags": {}, "datapoints": pts}] \
            if pts else []

    pts = []
    covered_start = False
    for a, b, v in HELD:
        if b >= start and a <= end:
            pts.append([a * 1000, v])
            if b != a:
                pts.append([b * 1000, v])
            if a <= start <= b:
                covered_start = True
    if not covered_start and prev_seconds > 0:
        prev_lo = start - prev_seconds
        before = [(a, b, v) for a, b, v in HELD if prev_lo <= b < start]
        if before:
            pts.insert(0, [before[-1][1] * 1000, before[-1][2]])
    if start <= EOV <= end:
        pts.append([EOV * 1000, None])
    return [{"label": "RunCtrl.RootController", "isString": True, "tags": {}, "datapoints": pts}] \
        if pts else []


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10.0)

    def _send(self, status: int, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        if "/tdaq/pbeast/" not in u.path:
            self._send(404, {"error": "not_found"})
            return
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        method = u.path.rsplit("/", 1)[-1]
        body = {"health": {"healthy": True, "servers": [{"name": "SIMULATED"}]},
                "getPartitionNames": {"list": ["SIM_ATLAS"]},
                "getClassNames": {"list": ["RCStateInfo"]},
                "getAttributeNames": {"list": ["state"]},
                "getObjectNames": {"list": ["RunCtrl.RootController"]}}.get(method)
        if method == "readSeries":
            try:
                sid = q["id"]
                start = int(q["from"])
                end = int(q["to"])
                prev = int(q.get("prevInterval", "0"))
                show_all = q.get("showAllUpdates", "false").lower() == "true"
            except (KeyError, ValueError):
                self._send(400, {"error": "bad_request", "detail": "missing or invalid query params"})
                return
            body = read_series(sid, start, end, prev_seconds=prev, show_all_updates=show_all)
        if body is None:
            self._send(400, {"error": "bad_request"})
            return
        self._send(200, body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print("SIMULATED P-BEAST on http://127.0.0.1:8090 (invented data)")
    ThreadingHTTPServer(("127.0.0.1", 8090), Handler).serve_forever()
