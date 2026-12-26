"""Stress workload for specs/booking-service (NFR-1).

1. Start-up: median time from launch to a 200 on GET /health over 3 starts.
2. Preload: 100 rooms, then 20,000 non-overlapping bookings (200 per room, 4 per
   day over 50 days) from 16 parallel clients -> write throughput.
3. Mixed load for 15 s: 12 clients read (availability and filtered booking lists
   of preloaded days, alternating), 4 clients book new slots -> total requests/s
   and the worst p99 latency of the two streams.
4. Validation: the number of stored bookings and the availability of sample days
   must match what was sent, otherwise the throughput metrics carry an error.
5. Peak RSS of the server over the whole run.

Every size scales with HARNESS_PERF_SCALE.
"""
from __future__ import annotations

import statistics
import threading
from datetime import date, timedelta

from harness_lib import perf

ROOMS = 100
SLOTS = [("08:00", "09:30"), ("10:00", "11:00"), ("13:00", "14:30"), ("15:00", "17:00")]
FREE = [("09:30", "10:00"), ("11:00", "13:00"), ("14:30", "15:00"), ("17:00", "18:00")]
BASE = date(2027, 1, 1)
WRITE_BASE = date(2030, 1, 1)
ROOM_IDS: list[int] = []   # filled with the ids the server assigns


def day(base: date, n: int) -> str:
    return (base + timedelta(days=n)).isoformat()


def preload_body(i: int) -> dict:
    room, k = i % ROOMS + 1, i // ROOMS
    d = day(BASE, k // len(SLOTS))
    s, e = SLOTS[k % len(SLOTS)]
    return {"room_id": ROOM_IDS[room - 1], "start": f"{d}T{s}:00Z", "end": f"{d}T{e}:00Z", "attendees": 2}


def write_body(i: int) -> dict:
    d = day(WRITE_BASE, i // ROOMS)
    return {"room_id": ROOM_IDS[i % ROOMS], "start": f"{d}T09:00:00Z", "end": f"{d}T10:00:00Z", "attendees": 1}


def workload(p) -> None:
    p.declare("startup_s", "s", "lower", "resource", "median time from launch to GET /health = 200 (3 starts)")
    p.declare("write_rps", "req/s", "higher", "performance", "POST /bookings, 16 clients, preloading 20,000 bookings")
    p.declare("mixed_rps", "req/s", "higher", "performance", "12 reading + 4 booking clients for 15 s, 20,000 bookings stored")
    p.declare("mixed_p99_ms", "ms", "lower", "performance", "worst p99 latency of the reads and the writes in the mixed load")
    p.declare("peak_rss_mb", "MB", "lower", "resource", "peak server memory over preload and mixed load")

    n_book = max(ROOMS * len(SLOTS), int(20_000 * p.scale) // ROOMS * ROOMS)
    days = n_book // ROOMS // len(SLOTS)
    mixed_s = max(2.0, 15.0 * p.scale)
    p.details.update(bookings=n_book, days=days, mixed_s=mixed_s)
    p.note(f"NFR-1: {ROOMS} rooms, {n_book} bookings, mixed load {mixed_s:.0f} s from 16 clients "
           "(the Python load client tops out at a few thousand requests/s)")

    starts = []
    for _ in range(3):
        with p.subject.server(timeout=60) as srv:
            starts.append(srv.startup_s)
    p.set("startup_s", statistics.median(starts))

    with p.subject.server(timeout=60) as srv:
        for r in range(ROOMS):
            resp = srv.post("/rooms", json={"name": f"Room {r + 1:03d}", "capacity": 20})
            try:
                rid = resp.json().get("id") if resp.status == 201 else None
            except (AssertionError, AttributeError):
                rid = None
            if isinstance(rid, int):
                ROOM_IDS.append(rid)
            else:
                msg = f"room {r + 1}: status {resp.status}, body {resp.text[:200]!r}"
                for m in ("write_rps", "mixed_rps", "mixed_p99_ms"):
                    p.set(m, None, error=msg)
                p.set("peak_rss_mb", srv.peak_rss_kb() / 1024)
                return

        pre = perf.http_load(srv, "POST", "/bookings", concurrency=16, duration_s=240, json=preload_body,
                             ok_status={201}, max_requests=n_book)
        p.details["preload"] = pre
        pre_err = None
        if pre["errors"] or pre["requests"] < n_book:
            pre_err = f"preload: {pre['requests']} of {n_book} sent, {pre['errors']} errors {pre['error_samples'][:3]}"
        p.set("write_rps", pre["rps"], error=pre_err)

        results: dict = {}

        def reads() -> None:
            def path(i: int) -> str:
                room, d = ROOM_IDS[i % ROOMS], day(BASE, (i // ROOMS) % days)
                return f"/rooms/{room}/availability?date={d}" if i % 2 == 0 else f"/bookings?room_id={room}&date={d}"
            results["reads"] = perf.http_load(srv, "GET", path, concurrency=12, duration_s=mixed_s, ok_status={200})

        def writes() -> None:
            results["writes"] = perf.http_load(srv, "POST", "/bookings", concurrency=4, duration_s=mixed_s,
                                               json=write_body, ok_status={201})

        threads = [threading.Thread(target=reads), threading.Thread(target=writes)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        rd, wr = results["reads"], results["writes"]
        p.details["mixed"] = {"reads": rd, "writes": wr}

        problems = [pre_err] if pre_err else []
        if rd["errors"] or wr["errors"]:
            problems.append(f"mixed load: {rd['errors']} read and {wr['errors']} write errors "
                            f"{(rd['error_samples'] + wr['error_samples'])[:3]}")
        listed = srv.get("/bookings", timeout=60)
        want = n_book - pre["errors"] + wr["requests"] - wr["errors"]
        try:
            got = len(listed.json())
        except AssertionError:
            got = None
        if got != want:
            problems.append(f"GET /bookings lists {got} bookings, {want} were created")
        for k in (0, days // 2, days - 1):
            d = day(BASE, k)
            r = srv.get(f"/rooms/{ROOM_IDS[k % ROOMS]}/availability?date={d}")
            exp = [{"start": f"{d}T{s}:00Z", "end": f"{d}T{e}:00Z"} for s, e in FREE]
            try:
                ok = r.status == 200 and r.json().get("free") == exp
            except AssertionError:
                ok = False
            if not ok:
                problems.append(f"availability of room {ROOM_IDS[k % ROOMS]} on {d} is wrong: {r.text[:200]!r}")
        err = "; ".join(problems) or None
        if err:
            p.set("write_rps", pre["rps"], error=err)
        total = rd["requests"] - rd["errors"] + wr["requests"] - wr["errors"]
        dur = max(rd["duration_s"], wr["duration_s"]) or mixed_s
        p99s = [x["p99_ms"] for x in (rd, wr) if x.get("p99_ms") is not None]
        p.set("mixed_rps", total / dur if total else None, error=err)
        p.set("mixed_p99_ms", max(p99s) if p99s else None, error=err)
        p.set("peak_rss_mb", srv.peak_rss_kb() / 1024)


if __name__ == "__main__":
    raise SystemExit(perf.run_perf_main(workload))
