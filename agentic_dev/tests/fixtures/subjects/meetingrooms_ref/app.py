"""meeting-rooms reference implementation (stdlib only)."""
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

MAX_BODY = 1 << 20
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


# ------------------------------------------------------------------ directory
class Directory:
    """Caches GET /rooms; one fetch at a time; serves stale data when the directory fails."""

    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cv = threading.Condition()
        self.rooms = None          # id -> room
        self.etag = None
        self.expires = 0.0
        self.fetching = False
        self.generation = 0
        self.last_error = None
        self.retry_after = 0.0     # no new attempt before this time after a failure

    def get(self):
        with self.cv:
            gen = self.generation
            while True:
                now = time.monotonic()
                if self.rooms is not None and now < self.expires:
                    return self.rooms
                if self.generation != gen:          # a fetch finished while we waited
                    if self.rooms is not None:
                        return self.rooms
                    raise ApiError(503, f"room directory unavailable: {self.last_error}")
                if now < self.retry_after:
                    if self.rooms is not None:
                        return self.rooms
                    raise ApiError(503, f"room directory unavailable: {self.last_error}")
                if not self.fetching:
                    self.fetching = True
                    break
                self.cv.wait(10)
        try:
            self._fetch()
        finally:
            with self.cv:
                self.fetching = False
                self.generation += 1
                self.cv.notify_all()
        with self.cv:
            if self.rooms is not None:
                return self.rooms
            raise ApiError(503, f"room directory unavailable: {self.last_error}")

    def _fetch(self):
        deadline = time.monotonic() + 8
        while True:
            req = urllib.request.Request(self.base + "/rooms")
            if self.etag and self.rooms is not None:
                req.add_header("If-None-Match", self.etag)
            try:
                with urllib.request.urlopen(req, timeout=3) as resp:
                    data = json.loads(resp.read())
                    rooms = {r["id"]: r for r in data}
                    with self.cv:
                        self.rooms, self.etag = rooms, resp.headers.get("ETag")
                        self.expires = time.monotonic() + max_age(resp.headers)
                    return
            except urllib.error.HTTPError as e:
                if e.code == 304:
                    with self.cv:
                        self.expires = time.monotonic() + max_age(e.headers)
                        self.etag = e.headers.get("ETag") or self.etag
                    return
                if e.code == 429 and self.rooms is None:
                    wait = min(float(e.headers.get("Retry-After") or 1), 3.0)
                    if time.monotonic() + wait < deadline:
                        time.sleep(wait)
                        continue
                err = f"HTTP {e.code}"
            except (OSError, ValueError, KeyError, TypeError) as e:
                err = str(e)
            with self.cv:
                self.last_error = err
                self.retry_after = time.monotonic() + 1.0
            return


def max_age(headers):
    m = re.search(r"max-age=(\d+)", headers.get("Cache-Control") or "")
    return int(m.group(1)) if m else 0


# ---------------------------------------------------------------- bookings
def parse_time(s, what):
    if not isinstance(s, str):
        raise ApiError(400, f"{what} must be a string")
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(400, f"{what} is not an ISO 8601 time") from None
    if t.tzinfo is None:
        raise ApiError(400, f"{what} needs a UTC offset")
    return t.astimezone(timezone.utc)


def fmt(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


class Store:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "journal.jsonl")
        self.lock = threading.Lock()
        self.bookings = {}     # id -> dict (active only)
        self.keys = {}         # key -> (body, id, booking json)
        self.next_id = 1
        self._load()
        self.f = open(self.path, "a", encoding="utf-8")

    def _load(self):
        if not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue            # torn last line from a crash
                if rec["op"] == "create":
                    b = rec["booking"]
                    self.bookings[b["id"]] = b
                    self.next_id = max(self.next_id, b["id"] + 1)
                    if rec.get("key"):
                        self.keys[rec["key"]] = (rec["body"], b["id"], b)
                elif rec["op"] == "cancel":
                    self.bookings.pop(rec["id"], None)

    def _append(self, rec):
        self.f.write(json.dumps(rec) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())

    def create(self, body, key, room):
        start, end, n = body["_start"], body["_end"], body["attendees"]
        with self.lock:
            for b in self.bookings.values():
                if b["room"] == room["id"] and parse_time(b["start"], "") < end and start < parse_time(b["end"], ""):
                    raise ApiError(409, f"overlaps booking {b['id']}")
            b = {"id": self.next_id, "room": room["id"], "start": fmt(start), "end": fmt(end), "attendees": n}
            canon = {k: body[k] for k in ("room", "start", "end", "attendees")}
            self._append({"op": "create", "booking": b, "key": key, "body": canon})
            self.next_id += 1
            self.bookings[b["id"]] = b
            if key:
                self.keys[key] = (canon, b["id"], b)
            return b

    def cancel(self, bid):
        with self.lock:
            if bid not in self.bookings:
                raise ApiError(404, "no such booking")
            self._append({"op": "cancel", "id": bid})
            del self.bookings[bid]


STORE = None
DIRECTORY = None


def room_of(rid):
    rooms = DIRECTORY.get()
    room = rooms.get(rid)
    if room is None:
        raise ApiError(404, f"no room {rid!r}")
    return room


def create_booking(raw, key):
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        body = None
    if key:
        with STORE.lock:
            known = STORE.keys.get(key)
        if known:
            canon = {k: body.get(k) for k in ("room", "start", "end", "attendees")} if isinstance(body, dict) else None
            if canon != known[0]:
                raise ApiError(409, "Idempotency-Key already used with another request")
            return 200, known[2]
    if not isinstance(body, dict):
        raise ApiError(400, "body must be a JSON object")
    for f in ("room", "start", "end", "attendees"):
        if f not in body:
            raise ApiError(400, f"missing {f}")
    n = body["attendees"]
    if not isinstance(body["room"], str) or not isinstance(n, int) or isinstance(n, bool):
        raise ApiError(400, "room must be a string and attendees an integer")
    start, end = parse_time(body["start"], "start"), parse_time(body["end"], "end")
    for t in (start, end):
        if t.minute % 15 or t.second or t.microsecond:
            raise ApiError(400, "times must be on 15-minute boundaries")
    if not start < end <= start + timedelta(hours=4):
        raise ApiError(400, "end must be after start, at most 4 hours")
    if start.date() != end.date() and not (end.time().hour == 0 and end.time().minute == 0
                                          and end.date() == start.date() + timedelta(days=1)):
        raise ApiError(400, "a booking is on one day")
    if end <= datetime.now(timezone.utc):
        raise ApiError(400, "the meeting is already over")
    if n < 1:
        raise ApiError(400, "attendees must be at least 1")
    room = room_of(body["room"])
    s_min = start.hour * 60 + start.minute
    e_min = s_min + int((end - start).total_seconds() // 60)
    if s_min < hm(room["open"]) or e_min > hm(room["close"]):
        raise ApiError(400, "outside the room's opening hours")
    if n > room["capacity"]:
        raise ApiError(400, "more attendees than the room holds")
    body["_start"], body["_end"] = start, end
    with STORE.lock:            # a parallel request with the same key may have won meanwhile
        known = STORE.keys.get(key) if key else None
    if known:
        return 200, known[2]
    if key:
        with KEY_LOCK:
            with STORE.lock:
                known = STORE.keys.get(key)
            if known:
                return 200, known[2]
            return 201, STORE.create(body, key, room)
    return 201, STORE.create(body, key, room)


KEY_LOCK = threading.Lock()


def parse_day(q):
    s = q.get("date")
    if not s or not DATE_RE.fullmatch(s):
        raise ApiError(400, "date=YYYY-MM-DD is required")
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ApiError(400, "not a real date") from None


def free_time(rid, q):
    d = parse_day(q)
    room = room_of(rid)
    base = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    lo, hi = base + timedelta(minutes=hm(room["open"])), base + timedelta(minutes=hm(room["close"]))
    with STORE.lock:
        busy = sorted((parse_time(b["start"], ""), parse_time(b["end"], "")) for b in STORE.bookings.values()
                      if b["room"] == rid)
    free, cur = [], lo
    for s, e in busy:
        if e <= cur or s >= hi:
            continue
        if s > cur:
            free.append((cur, s))
        cur = max(cur, e)
    if cur < hi:
        free.append((cur, hi))
    return {"room": rid, "date": q["date"], "free": [{"start": fmt(a), "end": fmt(b)} for a, b in free]}


def list_bookings(q):
    lo = parse_time(q["from"], "from") if "from" in q else None
    hi = parse_time(q["to"], "to") if "to" in q else None
    with STORE.lock:
        items = list(STORE.bookings.values())
    out = []
    for b in items:
        s, e = parse_time(b["start"], ""), parse_time(b["end"], "")
        if "room" in q and b["room"] != q["room"]:
            continue
        if (lo and e <= lo) or (hi and s >= hi):
            continue
        out.append((s, b["id"], b))
    return [b for _, _, b in sorted(out, key=lambda x: (x[0], x[1]))]


def booking_id(s):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", s):
        raise ApiError(404, "no such booking")
    return int(s)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *a):
        pass

    def send_json(self, status, obj=None):
        data = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(status)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            raise ApiError(413 if n > 0 else 400, "bad or too large body")
        return self.rfile.read(n)

    def dispatch(self, method):
        try:
            u = urlsplit(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
            parts = [p for p in u.path.split("/") if p]
            self.send_json(*self.route(method, parts, q))
        except ApiError as e:
            self.send_json(e.status, {"error": e.message})
        except Exception as e:  # noqa: BLE001
            self.send_json(500, {"error": f"internal error: {e}"})

    def route(self, method, parts, q):
        def only(*m):
            if method not in m:
                raise ApiError(405, "method not allowed")
        if parts == ["health"]:
            only("GET")
            return 200, {"status": "ok"}
        if parts == ["rooms"]:
            only("GET")
            return 200, sorted(DIRECTORY.get().values(), key=lambda r: r["id"])
        if len(parts) == 2 and parts[0] == "rooms":
            only("GET")
            return 200, room_of(parts[1])
        if len(parts) == 3 and parts[0] == "rooms" and parts[2] == "free":
            only("GET")
            return 200, free_time(parts[1], q)
        if parts == ["bookings"]:
            only("GET", "POST")
            if method == "POST":
                return create_booking(self.body(), self.headers.get("Idempotency-Key"))
            return 200, list_bookings(q)
        if len(parts) == 2 and parts[0] == "bookings":
            only("GET", "DELETE")
            bid = booking_id(parts[1])
            if method == "DELETE":
                STORE.cancel(bid)
                return 204, None
            with STORE.lock:
                b = STORE.bookings.get(bid)
            if b is None:
                raise ApiError(404, "no such booking")
            return 200, b
        raise ApiError(404, "not found")

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def do_PUT(self):
        self.dispatch("PUT")


def main():
    global STORE, DIRECTORY
    STORE = Store(os.environ.get("DATA_DIR", "data"))
    DIRECTORY = Directory(os.environ.get("DIRECTORY_URL", "http://127.0.0.1:9000"))
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.request_queue_size = 128
    srv = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", "8080"))), Handler)
    signal.signal(signal.SIGTERM, lambda *a: (srv.server_close(), sys.exit(0)))
    sys.setrecursionlimit(2000)
    srv.serve_forever()


if __name__ == "__main__":
    main()
