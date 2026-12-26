"""Shared helpers for the meeting-rooms acceptance tests (not a test module).

Every test runs the subject against a fresh fake directory (`directory_mock`)
and its own DATA_DIR. SPEC.md is deliberately terse, so the helpers accept every
reasonable reading of what it leaves open: ids may be numbers or strings, times
are compared as instants, a cancelled booking may disappear or be marked
cancelled, DELETE may answer 200 or 204, invalid input may be 400 or 422.
"""
from __future__ import annotations

import contextlib
import signal
import threading
import time
from datetime import datetime, timezone

from harness_lib import expect, measure

from directory_mock import Directory

DAY = "2027-03-01"
BAD_INPUT = (400, 422)


def at(hhmm: str, day: str = DAY) -> str:
    return f"{day}T{hhmm}:00Z"


def inst(s) -> datetime:
    expect(isinstance(s, str), f"expected a time string, got {s!r}")
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise AssertionError(f"not an ISO 8601 time: {s!r}") from None
    expect(d.tzinfo is not None, f"time without a UTC offset: {s!r}")
    return d.astimezone(timezone.utc)


def body(r, what: str = "response"):
    try:
        return r.json()
    except AssertionError:
        raise AssertionError(f"{what}: body is not JSON (status {r.status}): {r.text[:200]!r}") from None


def expect_status(r, statuses, what: str):
    statuses = statuses if isinstance(statuses, (tuple, list, set)) else (statuses,)
    expect(r.status in statuses, f"{what}: expected {statuses}, got {r.status}: {r.text[:300]!r}")
    return r


def expect_error(r, statuses, what: str) -> dict:
    expect_status(r, statuses, what)
    data = body(r, what)
    expect(isinstance(data, dict) and isinstance(data.get("error"), str),
           f"{what}: error body must be {{\"error\": \"...\"}}, got {data!r}")
    return data


def start_server(ctx, directory: Directory | None, data_dir, timeout: float = 60):
    env = {"DATA_DIR": str(data_dir), "DIRECTORY_URL": directory.url if directory else "http://127.0.0.1:9"}
    return ctx.server(env=env, timeout=timeout, stop_grace_s=10.0)


@contextlib.contextmanager
def service(ctx, directory: Directory | None = None, data_dir=None, **dir_kw):
    """Yields (srv, directory, data_dir). A directory is created unless one is given."""
    own = directory is None
    d = Directory(**{"latency": 0.05, **dir_kw}).start() if own else directory
    data_dir = data_dir or ctx.path("data")
    try:
        with start_server(ctx, d, data_dir) as srv:
            yield srv, d, data_dir
    finally:
        if own:
            d.stop()


def kill9(srv) -> None:
    """kill -9 the whole server process group, as a crash would."""
    measure.kill_group(srv.pid, signal.SIGKILL)
    deadline = time.time() + 10
    while srv.alive() and time.time() < deadline:
        time.sleep(0.05)
    expect(not srv.alive(), "server survived SIGKILL")


def post_booking(srv, room, start, end, attendees=1, key=None, timeout=15):
    headers = {"Idempotency-Key": key} if key else None
    return srv.post("/bookings", json={"room": room, "start": start, "end": end, "attendees": attendees},
                    headers=headers, timeout=timeout)


def check_booking(b, room, start, end, attendees, what="booking") -> dict:
    expect(isinstance(b, dict) and "id" in b and b["id"] not in (None, ""), f"{what}: no id in {b!r}")
    expect(b.get("room") == room, f"{what}: room {b.get('room')!r}, expected {room!r}")
    expect(inst(b.get("start")) == inst(start) and inst(b.get("end")) == inst(end),
           f"{what}: {b.get('start')!r}..{b.get('end')!r}, expected {start}..{end}")
    expect(b.get("attendees") == attendees, f"{what}: attendees {b.get('attendees')!r}, expected {attendees}")
    return b


def make_booking(srv, room, start, end, attendees=1, key=None) -> dict:
    r = post_booking(srv, room, start, end, attendees, key)
    expect_status(r, 201, f"booking {room} {start}..{end}")
    return check_booking(body(r, "booking"), room, start, end, attendees)


def bid(b) -> str:
    return str(b["id"])


def is_cancelled(b) -> bool:
    return any("cancel" in str(b.get(k, "")).lower() for k in ("status", "state")) or b.get("cancelled") is True \
        or b.get("canceled") is True


def active(items) -> list:
    expect(isinstance(items, list), f"expected a JSON array, got {items!r}")
    return [b for b in items if isinstance(b, dict) and not is_cancelled(b)]


def list_bookings(srv, query: str = "") -> list:
    r = srv.get("/bookings" + query)
    expect_status(r, 200, f"GET /bookings{query}")
    return active(body(r, "list"))


def cancel(srv, booking_id) -> None:
    expect_status(srv.delete(f"/bookings/{booking_id}"), (200, 204), f"DELETE /bookings/{booking_id}")


def gone(srv, booking_id) -> bool:
    r = srv.get(f"/bookings/{booking_id}")
    if r.status in (404, 410):
        return True
    return r.status == 200 and is_cancelled(body(r))


def free_of(srv, room, day: str = DAY) -> list[tuple[datetime, datetime]]:
    r = srv.get(f"/rooms/{room}/free?date={day}", timeout=15)
    expect_status(r, 200, f"free time of {room} on {day}")
    data = body(r, "free")
    items = data.get("free") if isinstance(data, dict) else data
    expect(isinstance(items, list), f"free time needs a list of intervals: {data!r}")
    try:
        return [(inst(f["start"]), inst(f["end"])) for f in items]
    except (TypeError, KeyError):
        raise AssertionError(f"free intervals need start and end: {items!r}") from None


def span(*pairs, day: str = DAY) -> list[tuple[datetime, datetime]]:
    return [(inst(at(a, day)), inst(at(b, day))) for a, b in pairs]


def get_rooms(srv) -> dict:
    r = srv.get("/rooms", timeout=15)
    expect_status(r, 200, "GET /rooms")
    data = body(r, "rooms")
    expect(isinstance(data, list), f"GET /rooms must be an array: {data!r}")
    return {x.get("id"): x for x in data if isinstance(x, dict)}


def parallel(n: int, fn) -> list:
    barrier = threading.Barrier(n)
    out: list = [None] * n

    def run(i: int) -> None:
        try:
            barrier.wait(timeout=30)
        except threading.BrokenBarrierError:
            pass
        try:
            out[i] = fn(i)
        except Exception as e:  # noqa: BLE001
            out[i] = e

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    errs = [o for o in out if isinstance(o, Exception) or o is None]
    expect(not errs, f"client errors: {errs[:3]!r}")
    return out
