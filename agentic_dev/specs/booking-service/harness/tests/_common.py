"""Shared helpers for the booking-service acceptance tests (not a test module).

Written from SPEC.md alone. Assertions check status codes, the `error` code and
the JSON values the spec defines; never message wording, header case or timing.
"""
from __future__ import annotations

import threading

from harness_lib import expect, expect_status

DAY = "2027-03-01"


def at(hhmm: str, day: str = DAY) -> str:
    """'09:30' -> '2027-03-01T09:30:00Z'."""
    return f"{day}T{hhmm}:00Z"


def body_json(r, what: str):
    try:
        return r.json()
    except AssertionError:
        raise AssertionError(f"{what}: body is not JSON (status {r.status}): {r.text[:200]!r}") from None


def expect_error(r, status, code, what: str = "") -> dict:
    """Status (int or tuple) and the `error` member; returns the body."""
    label = f"{what}: " if what else ""
    statuses = status if isinstance(status, (tuple, list, set)) else (status,)
    expect(r.status in statuses, f"{label}expected status {status}, got {r.status}: {r.text[:300]!r}")
    data = body_json(r, label + "error response")
    expect(isinstance(data, dict), f"{label}error body is not an object: {data!r}")
    codes = code if isinstance(code, (tuple, list, set)) else (code,)
    expect(data.get("error") in codes, f"{label}expected error {code!r}, got {data.get('error')!r} in {data!r}")
    return data


def make_room(srv, name: str = "Aquarium", capacity: int = 8) -> dict:
    r = srv.post("/rooms", json={"name": name, "capacity": capacity})
    expect_status(r, 201)
    room = body_json(r, "POST /rooms")
    expect(isinstance(room, dict) and isinstance(room.get("id"), int) and not isinstance(room.get("id"), bool),
           f"room without an integer id: {room!r}")
    return room


def post_booking(srv, room_id, start: str, end: str, attendees=1, key: str | None = None):
    headers = {"Idempotency-Key": key} if key is not None else None
    return srv.post("/bookings", json={"room_id": room_id, "start": start, "end": end, "attendees": attendees},
                    headers=headers)


def make_booking(srv, room_id, start: str, end: str, attendees=1) -> dict:
    r = post_booking(srv, room_id, start, end, attendees)
    expect(r.status == 201, f"booking {start}..{end} in room {room_id}: expected 201, got {r.status}: {r.text[:300]!r}")
    b = body_json(r, "POST /bookings")
    expect(isinstance(b, dict) and isinstance(b.get("id"), int), f"booking without an integer id: {b!r}")
    return b


def get_list(srv, path: str) -> list:
    r = srv.get(path)
    expect(r.status == 200, f"GET {path}: expected 200, got {r.status}: {r.text[:300]!r}")
    data = body_json(r, f"GET {path}")
    expect(isinstance(data, list), f"GET {path}: expected a JSON array, got {data!r}")
    return data


def free_of(srv, room_id, day: str = DAY) -> list[tuple[str, str]]:
    r = srv.get(f"/rooms/{room_id}/availability?date={day}")
    expect(r.status == 200, f"availability: expected 200, got {r.status}: {r.text[:300]!r}")
    data = body_json(r, "availability")
    expect(isinstance(data, dict) and isinstance(data.get("free"), list), f"availability without a free list: {data!r}")
    try:
        return [(f["start"], f["end"]) for f in data["free"]]
    except (TypeError, KeyError):
        raise AssertionError(f"free entries need start and end: {data['free']!r}") from None


def parallel(n: int, fn) -> list:
    """Run fn(i) for i in range(n) in n threads released together; results in order."""
    barrier = threading.Barrier(n)
    out: list = [None] * n

    def run(i: int) -> None:
        try:
            barrier.wait(timeout=30)
        except threading.BrokenBarrierError:
            pass
        try:
            out[i] = fn(i)
        except Exception as e:  # noqa: BLE001 - reported by the caller
            out[i] = e

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out
