"""A small Webis stand-in for tests: a real HTTP server on 127.0.0.1 that answers fixed
replies by path and counts the requests it served (so a test can show that a replay never
reached it). Used by test_cassette.py."""

import http.server
import json
import threading


class FakeWebis:
    def __init__(self, routes: dict[str, tuple[int, object]]):
        """routes: path -> (HTTP status, JSON body)."""
        self.routes = routes
        self.hits: list[str] = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?", 1)[0]
                fake.hits.append(path)
                status, body = fake.routes.get(path, (404, {
                    "error": "invalid_object", "error_description": f"no {path}"}))
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Server", "fake-webis")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
