"""A controllable fake of the company room directory (SPEC.md, "The directory").

Used by the acceptance tests and the perf workload. It runs in a thread of the
harness process on a free 127.0.0.1 port and counts what the subject asks it.

    with Directory(max_age=30, latency=0.2, rate=5, burst=5) as d:
        env = {"DIRECTORY_URL": d.url}
        ...
        d.set_room("r-booth", capacity=6)   # bumps the ETag
        d.fail = 500                         # or 503; None = healthy
        d.stop()                             # connection refused from now on
"""
from __future__ import annotations

import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_ROOMS = [
    {"id": "r-aquarium", "name": "Aquarium", "capacity": 8, "open": "08:00", "close": "18:00"},
    {"id": "r-booth", "name": "Booth", "capacity": 2, "open": "09:00", "close": "17:00"},
    {"id": "r-hall", "name": "Great Hall", "capacity": 40, "open": "07:00", "close": "22:00"},
]


class Directory:
    def __init__(self, rooms=None, max_age: int = 30, latency: float = 0.2, rate: float = 5.0, burst: int = 5):
        self.rooms = {r["id"]: dict(r) for r in copy.deepcopy(rooms if rooms is not None else DEFAULT_ROOMS)}
        self.max_age = max_age
        self.latency = latency
        self.rate = rate
        self.burst = burst
        self.fail: int | None = None
        self.version = 1
        self.lock = threading.Lock()
        self.requests: list[dict] = []          # {"path", "inm", "status", "t"}
        self._tokens = float(burst)
        self._last = time.monotonic()
        self._srv: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------- control
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._srv.server_address[1]}"

    def etag(self) -> str:
        return f'"v{self.version}"'

    def set_room(self, room_id: str, **fields) -> None:
        with self.lock:
            self.rooms[room_id].update(fields)
            self.version += 1

    def remove_room(self, room_id: str) -> None:
        with self.lock:
            self.rooms.pop(room_id, None)
            self.version += 1

    def count(self, status: int | None = None, path_prefix: str = "/") -> int:
        with self.lock:
            return sum(1 for r in self.requests
                       if r["path"].startswith(path_prefix) and (status is None or r["status"] == status))

    def conditional(self) -> list[dict]:
        with self.lock:
            return [r for r in self.requests if r["inm"]]

    def reset_counts(self) -> None:
        with self.lock:
            self.requests.clear()

    # ----------------------------------------------------------- lifecycle
    def start(self) -> "Directory":
        directory = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def log_message(self, *a):
                pass

            def do_GET(self):
                directory._handle(self)

        ThreadingHTTPServer.daemon_threads = True
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()

    def __enter__(self) -> "Directory":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ------------------------------------------------------------ handling
    def _take_token(self) -> bool:
        now = time.monotonic()
        self._tokens = min(float(self.burst), self._tokens + (now - self._last) * self.rate)
        self._last = now
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False

    def _handle(self, h: BaseHTTPRequestHandler) -> None:
        path = h.path.split("?", 1)[0].rstrip("/") or "/"
        inm = h.headers.get("If-None-Match")
        with self.lock:
            allowed = self._take_token()
            fail = self.fail
            rooms = copy.deepcopy(self.rooms)
            etag = self.etag()
        if self.latency:
            time.sleep(self.latency)
        headers = {}
        if not allowed:
            status, body = 429, {"error": "rate limited"}
            headers["Retry-After"] = "1"
        elif fail:
            status, body = fail, {"error": "directory unavailable"}
        elif path == "/rooms":
            status, body = 200, sorted(rooms.values(), key=lambda r: r["id"])
        elif path.startswith("/rooms/") and path.count("/") == 2:
            room = rooms.get(path.split("/")[2])
            status, body = (200, room) if room else (404, {"error": "no such room"})
        else:
            status, body = 404, {"error": "not found"}
        if status == 200:
            headers["ETag"] = etag
            headers["Cache-Control"] = f"max-age={self.max_age}"
            if inm and etag in [t.strip() for t in inm.split(",")]:
                status, body = 304, None
        with self.lock:
            self.requests.append({"path": path, "inm": inm, "status": status, "t": time.monotonic()})
        data = b"" if body is None else json.dumps(body).encode()
        h.send_response(status)
        for k, v in headers.items():
            h.send_header(k, v)
        if body is not None:
            h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)
