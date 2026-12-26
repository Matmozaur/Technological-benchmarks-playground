import time

from harness_lib import expect, expect_eq, test

from _common import (at, body, expect_error, expect_status, free_of, get_rooms, make_booking, parallel, post_booking,
                     service, span)
from directory_mock import Directory


@test("cache.fresh_data_not_refetched", requirements=["FR-3"], tags=["functional"])
def fresh(ctx):
    with service(ctx, max_age=60) as (srv, d, _):
        for _ in range(10):
            get_rooms(srv)
        for room in ("r-aquarium", "r-booth", "r-hall"):
            for _ in range(3):
                expect_status(srv.get(f"/rooms/{room}", timeout=15), 200, f"GET /rooms/{room}")
            free_of(srv, room)
        make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
        make_booking(srv, "r-hall", at("09:00"), at("10:00"))
        n = d.count()
        expect(n <= 4, f"{n} directory calls for 3 rooms while the data was fresh (max-age 60); at most 4 needed")


@test("cache.revalidates_with_etag", requirements=["FR-3"], tags=["functional"])
def revalidates(ctx):
    with service(ctx, max_age=1) as (srv, d, _):
        get_rooms(srv)
        time.sleep(1.4)
        get_rooms(srv)
        cond = d.conditional()
        expect(cond, f"no If-None-Match after max-age expired; calls: {[r['path'] for r in d.requests]}")
        expect(any(d.etag() in r["inm"] for r in cond), f"If-None-Match did not carry the ETag: {cond}")
        expect(d.count(status=304) >= 1, "the directory never answered 304")


@test("cache.not_modified_refreshes", requirements=["FR-3"], tags=["edge_case"])
def not_modified_refreshes(ctx):
    with service(ctx, max_age=2) as (srv, d, _):
        get_rooms(srv)
        time.sleep(2.3)
        get_rooms(srv)          # revalidated (304)
        d.reset_counts()
        for _ in range(5):
            get_rooms(srv)
        expect_eq(d.count(), 0, "directory calls right after a 304 renewed the data")


@test("cache.changes_show_up", requirements=["FR-4"], tags=["functional"])
def changes(ctx):
    with service(ctx, max_age=1) as (srv, d, _):
        expect_error(post_booking(srv, "r-booth", at("10:00"), at("11:00"), 5), (400, 422), "5 people in a booth for 2")
        d.set_room("r-booth", capacity=6, open="07:00")
        time.sleep(1.4)
        room = body(expect_status(srv.get("/rooms/r-booth", timeout=15), 200, "GET /rooms/r-booth"))
        expect_eq((room.get("capacity"), room.get("open")), (6, "07:00"), "room after the directory changed")
        make_booking(srv, "r-booth", at("07:30"), at("08:30"), 5)
        expect_eq(free_of(srv, "r-booth")[0], span(("07:00", "07:30"))[0], "free time uses the new opening hours")


@test("cache.room_removed", requirements=["FR-4"], tags=["edge_case"])
def removed(ctx):
    with service(ctx, max_age=1) as (srv, d, _):
        get_rooms(srv)
        expect_status(srv.get("/rooms/r-booth", timeout=15), 200, "booth before removal")
        d.remove_room("r-booth")
        time.sleep(1.4)
        expect_eq(set(get_rooms(srv)), {"r-aquarium", "r-hall"}, "rooms after the booth was removed")
        expect_error(srv.get("/rooms/r-booth", timeout=15), 404, "removed room")
        expect_error(post_booking(srv, "r-booth", at("10:00"), at("11:00")), 404, "booking a removed room")


def _warm(srv):
    get_rooms(srv)
    for room in ("r-aquarium", "r-booth", "r-hall"):
        expect_status(srv.get(f"/rooms/{room}", timeout=15), 200, f"warm {room}")
        free_of(srv, room)


def _still_served(srv, what):
    expect_eq(set(get_rooms(srv)), {"r-aquarium", "r-booth", "r-hall"}, f"rooms {what}")
    expect_status(srv.get("/rooms/r-aquarium", timeout=15), 200, f"GET /rooms/r-aquarium {what}")
    make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
    expect_eq(free_of(srv, "r-aquarium"), span(("08:00", "09:00"), ("10:00", "18:00")), f"free time {what}")


@test("cache.stale_when_directory_errors", requirements=["FR-4"], tags=["robustness"])
def stale_5xx(ctx):
    with service(ctx, max_age=1) as (srv, d, _):
        _warm(srv)
        d.fail = 500
        time.sleep(1.4)
        _still_served(srv, "while the directory answers 500")


@test("cache.stale_when_directory_down", requirements=["FR-4"], tags=["robustness"], timeout=120)
def stale_down(ctx):
    with service(ctx, max_age=1) as (srv, d, _):
        _warm(srv)
        d.stop()
        time.sleep(1.4)
        _still_served(srv, "while the directory is unreachable")


@test("cache.stale_when_rate_limited", requirements=["FR-4"], tags=["robustness"], timeout=120)
def stale_429(ctx):
    with service(ctx, max_age=1) as (srv, d, _):
        _warm(srv)
        d.rate, d.burst, d._tokens = 0.0, 0, 0.0
        time.sleep(1.4)
        _still_served(srv, "while the directory answers only 429")


@test("cache.no_data_is_503", requirements=["FR-4", "IR-1"], tags=["robustness"])
def no_data(ctx):
    with service(ctx, max_age=30) as (srv, d, _):
        d.fail = 503
        expect_status(srv.get("/health"), 200, "health does not depend on the directory")
        expect_error(srv.get("/rooms", timeout=20), 503, "GET /rooms with no directory data")
        expect_error(srv.get("/rooms/r-aquarium", timeout=20), 503, "GET /rooms/{id} with no directory data")
        expect_error(post_booking(srv, "r-aquarium", at("09:00"), at("10:00"), timeout=20), 503,
                     "booking with no directory data")
        d.fail = None
        deadline = time.time() + 20      # recovery may take a back-off period; it must happen
        while True:
            r = post_booking(srv, "r-aquarium", at("09:00"), at("10:00"), timeout=20)
            if r.status == 201 or time.time() > deadline:
                break
            time.sleep(1)
        expect_status(r, 201, "booking once the directory is back")


@test("cache.starts_without_directory", requirements=["FR-4", "IR-1"], tags=["robustness"])
def starts_without(ctx):
    d = Directory(latency=0.02)
    d.start()
    d.stop()                     # its port now refuses connections
    with service(ctx, d) as (srv, _, _data):
        expect_status(srv.get("/health"), 200, "health with the directory unreachable")
        expect_error(srv.get("/rooms", timeout=20), 503, "GET /rooms with the directory unreachable")


@test("cache.one_call_for_concurrent_misses", requirements=["FR-3"], tags=["concurrency"], timeout=120)
def single_flight(ctx):
    with service(ctx, max_age=30, latency=0.5, rate=20, burst=20) as (srv, d, _):
        res = parallel(30, lambda i: srv.get("/rooms/r-aquarium/free?date=2027-03-01", timeout=20))
        st = sorted(r.status for r in res)
        expect(set(st) == {200}, f"parallel cold requests failed: {st}")
        n = d.count()
        expect(n <= 2, f"30 concurrent requests for one room caused {n} directory calls (expected 1, at most 2)")


@test("cache.one_call_after_expiry", requirements=["FR-3"], tags=["concurrency"], timeout=120)
def single_flight_expired(ctx):
    with service(ctx, max_age=1, latency=0.5, rate=20, burst=20) as (srv, d, _):
        get_rooms(srv)
        time.sleep(1.4)
        d.reset_counts()
        res = parallel(30, lambda i: srv.get("/rooms", timeout=20))
        expect(all(r.status == 200 for r in res), f"statuses {sorted(r.status for r in res)}")
        n = d.count()
        expect(n <= 2, f"30 concurrent requests on expired data caused {n} directory calls (expected 1)")


@test("cache.rate_limited_cold_burst", requirements=["FR-4", "FR-3"], tags=["concurrency"], timeout=120)
def rate_limit_burst(ctx):
    # A cold cache meets a rate-limiting directory (429 + Retry-After). SPEC.md allows either waiting and then
    # answering 200, or answering 503 (no data yet). Either way: no other errors, no hammering of the
    # directory, and real answers once the limit clears.
    with service(ctx, max_age=30, latency=0.3, rate=1, burst=1) as (srv, d, _):
        with d.lock:
            d._tokens = 0.0
            d._last = time.monotonic()
        paths = ["/rooms", "/rooms/r-hall", "/rooms/r-booth/free?date=2027-03-01", "/rooms/r-aquarium"]
        res = parallel(24, lambda i: srv.get(paths[i % 4], timeout=30))
        st = sorted(r.status for r in res)
        expect(set(st) <= {200, 503}, f"answers while the directory rate-limited must be 200 or 503: {st}")
        n429 = d.count(status=429)
        expect(n429 <= 8, f"24 concurrent requests got {n429} 429 answers from the directory: it was hammered")
        deadline = time.time() + 8
        while True:
            st = [srv.get(p, timeout=15).status for p in paths]
            if set(st) == {200} or time.time() > deadline:
                break
            time.sleep(0.5)
        expect(set(st) == {200}, f"still no data 8 s after the rate limit cleared: {dict(zip(paths, st))}")
