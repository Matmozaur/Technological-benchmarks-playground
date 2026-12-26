"""Stress workload for specs/meeting-rooms (NFR-1).

A fake directory with 100 rooms (50 ms latency, 10 requests/s, max-age 2 s) and:
1. start-up: median time to GET /health = 200 with an empty DATA_DIR (3 starts);
2. preload: 20,000 bookings from 16 clients -> write throughput (every write durable);
3. mixed load for 15 s: 12 clients read (free time, filtered lists), 4 book -> total
   requests/s, worst p99, and how many directory calls that took;
4. restart with the full DATA_DIR -> time until healthy again;
5. validation: stored booking counts before and after the restart and sample free
   time must match what was sent, otherwise the throughput metrics carry an error;
6. peak server memory.
Every size scales with HARNESS_PERF_SCALE.
"""
from __future__ import annotations

import statistics
import sys
import threading
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # directory_mock

from harness_lib import perf  # noqa: E402

from directory_mock import Directory  # noqa: E402

ROOMS = [{"id": f"r-{i:03d}", "name": f"Room {i:03d}", "capacity": 20, "open": "08:00", "close": "18:00"}
         for i in range(1, 101)]
SLOTS = [("08:00", "09:30"), ("10:00", "11:00"), ("13:00", "14:30"), ("15:00", "17:00")]
FREE = [("09:30", "10:00"), ("11:00", "13:00"), ("14:30", "15:00"), ("17:00", "18:00")]
BASE, WRITE_BASE = date(2027, 1, 1), date(2031, 1, 1)


def day(base: date, n: int) -> str:
    return (base + timedelta(days=n)).isoformat()


def preload_body(i: int) -> dict:
    k = i // len(ROOMS)
    d = day(BASE, k // len(SLOTS))
    s, e = SLOTS[k % len(SLOTS)]
    return {"room": ROOMS[i % len(ROOMS)]["id"], "start": f"{d}T{s}:00Z", "end": f"{d}T{e}:00Z", "attendees": 2}


def write_body(i: int) -> dict:
    d = day(WRITE_BASE, i // len(ROOMS))
    return {"room": ROOMS[i % len(ROOMS)]["id"], "start": f"{d}T09:00:00Z", "end": f"{d}T10:00:00Z", "attendees": 1}


def count_bookings(srv) -> int | None:
    try:
        data = srv.get("/bookings", timeout=120).json()
    except AssertionError:
        return None
    return len(data) if isinstance(data, list) else None


def workload(p) -> None:
    p.declare("startup_s", "s", "lower", "resource", "median time to GET /health = 200, empty DATA_DIR (3 starts)")
    p.declare("write_rps", "req/s", "higher", "performance", "POST /bookings from 16 clients, preloading 20,000 bookings")
    p.declare("mixed_rps", "req/s", "higher", "performance", "12 reading + 4 booking clients for 15 s, 20,000 bookings stored")
    p.declare("mixed_p99_ms", "ms", "lower", "performance", "worst p99 latency of reads and writes in the mixed load")
    p.declare("directory_calls", "calls", "lower", "resource", "directory requests during the 15 s mixed load (max-age 2 s)")
    p.declare("recovery_s", "s", "lower", "resource", "restart with 20,000 bookings in DATA_DIR until GET /health = 200")
    p.declare("peak_rss_mb", "MB", "lower", "resource", "peak server memory over preload and mixed load")

    per_room = max(len(SLOTS), int(200 * p.scale) // len(SLOTS) * len(SLOTS))
    n_book = per_room * len(ROOMS)
    days = per_room // len(SLOTS)
    mixed_s = max(2.0, 15.0 * p.scale)
    p.details.update(bookings=n_book, days=days, mixed_s=mixed_s)
    p.note(f"NFR-1: {len(ROOMS)} rooms, {n_book} bookings, {mixed_s:.0f} s mixed load from 16 clients, fake directory "
           "with 50 ms latency, 10 req/s, max-age 2 s (the Python load client tops out at a few thousand requests/s)")

    with Directory(rooms=ROOMS, max_age=2, latency=0.05, rate=10, burst=10) as d:
        env = {"DIRECTORY_URL": d.url}
        starts = []
        for k in range(3):
            with p.subject.server(timeout=60, env=dict(env, DATA_DIR=str(p.tmpdir / f"start{k}"))) as srv:
                starts.append(srv.startup_s)
        p.set("startup_s", statistics.median(starts))

        data_dir = str(p.tmpdir / "data")
        problems: list[str] = []
        with p.subject.server(timeout=60, env=dict(env, DATA_DIR=data_dir)) as srv:
            pre = perf.http_load(srv, "POST", "/bookings", concurrency=16, duration_s=300, json=preload_body,
                                 ok_status={201}, max_requests=n_book, timeout=30)
            p.details["preload"] = pre
            if pre["errors"] or pre["requests"] < n_book:
                problems.append(f"preload: {pre['requests']} of {n_book} sent, {pre['errors']} errors "
                                f"{pre['error_samples'][:3]}")
            p.set("write_rps", pre["rps"])

            results: dict = {}

            def reads() -> None:
                def path(i: int) -> str:
                    room, dd = ROOMS[i % len(ROOMS)]["id"], day(BASE, (i // len(ROOMS)) % days)
                    if i % 2 == 0:
                        return f"/rooms/{room}/free?date={dd}"
                    return f"/bookings?room={room}&from={dd}T00:00:00Z&to={dd}T23:59:00Z"
                results["reads"] = perf.http_load(srv, "GET", path, concurrency=12, duration_s=mixed_s, ok_status={200})

            def writes() -> None:
                results["writes"] = perf.http_load(srv, "POST", "/bookings", concurrency=4, duration_s=mixed_s,
                                                   json=write_body, ok_status={201})

            d.reset_counts()
            threads = [threading.Thread(target=reads), threading.Thread(target=writes)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            calls = d.count()
            rd, wr = results["reads"], results["writes"]
            p.details["mixed"] = {"reads": rd, "writes": wr, "directory_calls": calls}
            if rd["errors"] or wr["errors"]:
                problems.append(f"mixed load: {rd['errors']} read and {wr['errors']} write errors "
                                f"{(rd['error_samples'] + wr['error_samples'])[:3]}")
            want = n_book - pre["errors"] + wr["requests"] - wr["errors"]
            got = count_bookings(srv)
            if got != want:
                problems.append(f"GET /bookings lists {got} bookings, {want} were created")
            for k in (0, days // 2, days - 1):
                room, dd = ROOMS[k % len(ROOMS)]["id"], day(BASE, k)
                try:
                    data = srv.get(f"/rooms/{room}/free?date={dd}", timeout=30).json()
                    items = data.get("free") if isinstance(data, dict) else data
                    ok = [(f["start"][11:16], f["end"][11:16]) for f in items] == FREE
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    problems.append(f"free time of {room} on {dd} is wrong")
            total = rd["requests"] - rd["errors"] + wr["requests"] - wr["errors"]
            dur = max(rd["duration_s"], wr["duration_s"]) or mixed_s
            p99s = [x["p99_ms"] for x in (rd, wr) if x.get("p99_ms") is not None]
            p.set("directory_calls", calls)
            peak = srv.peak_rss_kb()

        with p.subject.server(timeout=120, env=dict(env, DATA_DIR=data_dir)) as srv:
            p.set("recovery_s", srv.startup_s)
            after = count_bookings(srv)
            if after != want:
                problems.append(f"after the restart GET /bookings lists {after} bookings, {want} were stored")
            peak = max(peak, srv.peak_rss_kb())

        err = "; ".join(problems) or None
        p.set("write_rps", pre["rps"], error=err)
        p.set("mixed_rps", total / dur if total else None, error=err)
        p.set("mixed_p99_ms", max(p99s) if p99s else None, error=err)
        p.set("peak_rss_mb", peak / 1024)


if __name__ == "__main__":
    raise SystemExit(perf.run_perf_main(workload))
