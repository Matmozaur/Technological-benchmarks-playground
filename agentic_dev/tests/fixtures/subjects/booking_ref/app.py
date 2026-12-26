"""booking-service reference implementation (stdlib only)."""
import calendar
import json
import os
import re
import threading
from datetime import date as Date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

INSTANT = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):(00|15|30|45):00Z")
DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
POS = re.compile(r"[1-9][0-9]*")
KEY = re.compile(r"[!-~]{1,64}")
MAX_BODY = 64 * 1024


class ApiError(Exception):
    def __init__(self, status, code, message="", **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message or code, extra


def real_date(y, m, d):
    if not 1970 <= y <= 9999:
        return None
    try:
        return Date(y, m, d)
    except ValueError:
        return None


def parse_instant(s):
    m = INSTANT.fullmatch(s)
    if not m:
        raise ApiError(422, "invalid_value", f"bad instant {s!r}")
    y, mo, d, h, mi = (int(g) for g in m.groups())
    if h > 23 or real_date(y, mo, d) is None:
        raise ApiError(422, "invalid_value", f"bad instant {s!r}")
    return calendar.timegm((y, mo, d, h, mi, 0)) // 60


def fmt(minutes):
    t = __import__("time").gmtime(minutes * 60)
    return f"{t.tm_year:04d}-{t.tm_mon:02d}-{t.tm_mday:02d}T{t.tm_hour:02d}:{t.tm_min:02d}:00Z"


def parse_date(s):
    m = DATE.fullmatch(s or "")
    d = real_date(*(int(g) for g in m.groups())) if m else None
    if d is None:
        raise ApiError(400, "bad_request", f"bad date {s!r}")
    return calendar.timegm((d.year, d.month, d.day, 0, 0, 0)) // 60


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def fold(name):
    return "".join(c.lower() if "A" <= c <= "Z" else c for c in name)


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.rooms = {}          # id -> room dict
        self.names = set()
        self.bookings = {}       # id -> (room_id, start, end, attendees)
        self.by_room = {}        # room_id -> set of booking ids
        self.keys = {}           # key -> (body value, booking json)
        self.next_room = 1
        self.next_booking = 1

    def booking_json(self, bid):
        rid, s, e, n = self.bookings[bid]
        return {"id": bid, "room_id": rid, "start": fmt(s), "end": fmt(e), "attendees": n}

    def create_room(self, body):
        if not isinstance(body, dict) or "name" not in body or "capacity" not in body:
            raise ApiError(400, "bad_request", "need name and capacity")
        name, cap = body["name"], body["capacity"]
        if not isinstance(name, str) or not is_int(cap):
            raise ApiError(400, "bad_request", "wrong types")
        if not 1 <= len(name) <= 64 or not name.strip() or not 1 <= cap <= 1000:
            raise ApiError(422, "invalid_value", "name or capacity out of range")
        with self.lock:
            if fold(name) in self.names:
                raise ApiError(409, "duplicate_name", "name taken")
            room = {"id": self.next_room, "name": name, "capacity": cap}
            self.next_room += 1
            self.rooms[room["id"]] = room
            self.names.add(fold(name))
            self.by_room[room["id"]] = set()
            return room

    def create_booking(self, raw, key):
        with self.lock:
            if key is not None and KEY.fullmatch(key) and key in self.keys:
                stored, snapshot = self.keys[key]
                try:
                    same = json.loads(raw.decode("utf-8")) == stored
                except Exception:  # noqa: BLE001
                    same = False
                if not same:
                    raise ApiError(422, "idempotency_mismatch", "key used with another body")
                return 200, snapshot
            body = parse_json(raw)
            fields = ("room_id", "start", "end", "attendees")
            if not isinstance(body, dict) or any(f not in body for f in fields):
                raise ApiError(400, "bad_request", "need room_id, start, end, attendees")
            rid, s, e, n = (body[f] for f in fields)
            if not is_int(rid) or not is_int(n) or not isinstance(s, str) or not isinstance(e, str):
                raise ApiError(400, "bad_request", "wrong types")
            if key is not None and not KEY.fullmatch(key):
                raise ApiError(422, "invalid_value", "bad Idempotency-Key")
            if rid < 1 or not 1 <= n <= 1000:
                raise ApiError(422, "invalid_value", "room_id or attendees out of range")
            start, end = parse_instant(s), parse_instant(e)
            if not start < end <= start + 480:
                raise ApiError(422, "invalid_value", "end must be after start, at most 8 hours")
            room = self.rooms.get(rid)
            if room is None:
                raise ApiError(404, "not_found", "no such room")
            if n > room["capacity"]:
                raise ApiError(422, "over_capacity", "too many attendees")
            clash = [(self.bookings[b][1], b) for b in self.by_room[rid]
                     if self.bookings[b][1] < end and start < self.bookings[b][2]]
            if clash:
                raise ApiError(409, "conflict", "overlaps a booking", conflicting_id=min(clash)[1])
            bid = self.next_booking
            self.next_booking += 1
            self.bookings[bid] = (rid, start, end, n)
            self.by_room[rid].add(bid)
            out = self.booking_json(bid)
            if key is not None:
                self.keys[key] = (body, out)
            return 201, out

    def list_bookings(self, q):
        rid = day = None
        if "room_id" in q:
            if not POS.fullmatch(q["room_id"]):
                raise ApiError(400, "bad_request", "bad room_id")
            rid = int(q["room_id"])
        if "date" in q:
            day = parse_date(q["date"])
        with self.lock:
            if rid is not None and rid not in self.rooms:
                raise ApiError(404, "not_found", "no such room")
            ids = self.by_room[rid] if rid is not None else self.bookings.keys()
            rows = [(self.bookings[b][1], b) for b in ids
                    if day is None or (self.bookings[b][1] < day + 1440 and day < self.bookings[b][2])]
            return [self.booking_json(b) for _, b in sorted(rows)]

    def availability(self, rid, q):
        if "date" not in q:
            raise ApiError(400, "bad_request", "date is required")
        day = parse_date(q["date"])
        with self.lock:
            if rid not in self.rooms:
                raise ApiError(404, "not_found", "no such room")
            busy = sorted((self.bookings[b][1], self.bookings[b][2]) for b in self.by_room[rid])
        lo, hi = day + 480, day + 1080
        free, cur = [], lo
        for s, e in busy:
            if e <= cur or s >= hi:
                continue
            if s > cur:
                free.append((cur, s))
            cur = max(cur, e)
            if cur >= hi:
                break
        if cur < hi:
            free.append((cur, hi))
        return {"room_id": rid, "date": q["date"], "free": [{"start": fmt(a), "end": fmt(b)} for a, b in free]}


def parse_json(raw):
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ApiError(400, "bad_request", "body is not valid JSON") from None


STORE = Store()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *a):
        pass

    def send_json(self, status, obj=None):
        data = b"" if obj is None else json.dumps(obj).encode("utf-8")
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
            self.close_connection = True
            raise ApiError(400, "bad_request", "bad Content-Length") from None
        if n > MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "bad_request", "body too large")
        return self.rfile.read(n) if n > 0 else b""

    def handle_any(self, method):
        try:
            u = urlsplit(self.path)
            q = {k: v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
            parts = [p for p in u.path.split("/") if p != ""] if u.path != "/" else []
            status, obj = self.route(method, parts, q)
            self.send_json(status, obj)
        except ApiError as e:
            self.send_json(e.status, {"error": e.code, "message": e.message, **e.extra})

    def route(self, method, parts, q):
        def allow(*methods):
            if method not in methods:
                raise ApiError(405, "method_not_allowed", f"{method} not allowed")

        def pid(s):
            if not POS.fullmatch(s):
                raise ApiError(404, "not_found", "no such resource")
            return int(s)

        if parts == ["health"]:
            allow("GET")
            return 200, {"status": "ok"}
        if parts == ["rooms"]:
            allow("GET", "POST")
            if method == "POST":
                return 201, STORE.create_room(parse_json(self.body()))
            with STORE.lock:
                return 200, [STORE.rooms[k] for k in sorted(STORE.rooms)]
        if len(parts) == 2 and parts[0] == "rooms":
            rid = pid(parts[1])
            allow("GET")
            with STORE.lock:
                room = STORE.rooms.get(rid)
            if room is None:
                raise ApiError(404, "not_found", "no such room")
            return 200, room
        if len(parts) == 3 and parts[0] == "rooms" and parts[2] == "availability":
            rid = pid(parts[1])
            allow("GET")
            return 200, STORE.availability(rid, q)
        if parts == ["bookings"]:
            allow("GET", "POST")
            if method == "POST":
                return STORE.create_booking(self.body(), self.headers.get("Idempotency-Key"))
            return 200, STORE.list_bookings(q)
        if len(parts) == 2 and parts[0] == "bookings":
            bid = pid(parts[1])
            allow("GET", "DELETE")
            with STORE.lock:
                if bid not in STORE.bookings:
                    raise ApiError(404, "not_found", "no such booking")
                if method == "GET":
                    return 200, STORE.booking_json(bid)
                rid = STORE.bookings.pop(bid)[0]
                STORE.by_room[rid].discard(bid)
                return 204, None
        raise ApiError(404, "not_found", "no such resource")

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_PUT(self):
        self.handle_any("PUT")

    def do_PATCH(self):
        self.handle_any("PATCH")

    def do_DELETE(self):
        self.handle_any("DELETE")


if __name__ == "__main__":
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.request_queue_size = 128
    srv = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", "8080"))), Handler)
    srv.serve_forever()
