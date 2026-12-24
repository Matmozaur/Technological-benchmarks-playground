#!/usr/bin/env python3
"""Tiny HTTP subject used by the harness_lib tests (fixture).

GET /health -> 200 {"status": "ok"}; POST /echo -> 200 with the JSON body echoed
(400 if the body is not JSON); GET /status/<code> -> that status; GET /slow?ms=N
sleeps N ms; anything else -> 404. Listens on $APP_PORT or $PORT (default 8080).

Test switches (environment): ECHO_FAIL_START=1 exits at once with code 3 and a
message on stderr; ECHO_IGNORE_SIGTERM=1 ignores SIGTERM; ECHO_CHILD_PIDFILE=path
spawns a background `sleep` child and writes its pid there; ECHO_UNHEALTHY=1 makes
/health answer 503.
"""
import json
import os
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1  # buffer the response; handle_one_request() flushes it in one write

    def log_message(self, fmt, *args):
        sys.stderr.write("access: " + (fmt % args) + "\n")

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Echo", "yes")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/health":
            if os.environ.get("ECHO_UNHEALTHY"):
                return self._send(503, {"status": "starting"})
            return self._send(200, {"status": "ok"})
        if url.path.startswith("/status/"):
            code = int(url.path.rsplit("/", 1)[1])
            return self._send(code, {"status": code})
        if url.path == "/slow":
            ms = int(parse_qs(url.query).get("ms", ["100"])[0])
            time.sleep(ms / 1000)
            return self._send(200, {"slept_ms": ms})
        return self._send(404, {"error": "not found", "path": url.path})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if urlparse(self.path).path != "/echo":
            return self._send(404, {"error": "not found"})
        try:
            obj = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self._send(400, {"error": "body is not JSON"})
        return self._send(200, obj)


def main():
    if os.environ.get("ECHO_FAIL_START"):
        print("boom: refusing to start (ECHO_FAIL_START)", file=sys.stderr, flush=True)
        return 3
    if os.environ.get("ECHO_IGNORE_SIGTERM"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    else:
        signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    pidfile = os.environ.get("ECHO_CHILD_PIDFILE")
    if pidfile:
        child = subprocess.Popen(["sleep", "300"])
        with open(pidfile, "w") as f:
            f.write(str(child.pid))
    port = int(os.environ.get("APP_PORT") or os.environ.get("PORT") or 8080)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    print(f"listening on 127.0.0.1:{port}", flush=True)
    try:
        srv.serve_forever(poll_interval=0.1)
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
