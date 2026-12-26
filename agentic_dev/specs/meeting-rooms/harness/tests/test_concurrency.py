from harness_lib import expect, expect_eq, test

from _common import at, body, expect_error, expect_status, kill9, list_bookings, parallel, post_booking, service, start_server
from directory_mock import Directory

N = 32


@test("conc.no_double_booking", requirements=["FR-6"], tags=["concurrency"], timeout=180)
def no_double(ctx):
    with service(ctx, rate=50, burst=50) as (srv, d, _):
        for rnd in range(4):
            h = 7 + 3 * rnd

            def go(i, h=h):   # all overlap h:15..h+1:00
                return post_booking(srv, "r-hall", at(f"{h:02d}:{(i % 2) * 15:02d}"), at(f"{h + 1:02d}:{(i % 3) * 15:02d}"))

            st = [r.status for r in parallel(N, go)]
            expect_eq(st.count(201), 1, f"round {rnd}: winners among {N} overlapping requests ({sorted(st)})")
            expect_eq(st.count(409), N - 1, f"round {rnd}: conflicts")
        expect_eq(len(list_bookings(srv)), 4, "bookings stored")


@test("conc.parallel_distinct", requirements=["FR-6", "FR-1"], tags=["concurrency"], timeout=180)
def distinct(ctx):
    with service(ctx, rate=50, burst=50) as (srv, d, _):
        res = parallel(N, lambda i: post_booking(srv, "r-hall", at(f"{7 + i % 14:02d}:00", f"2027-05-{1 + i // 14:02d}"),
                                                 at(f"{8 + i % 14:02d}:00", f"2027-05-{1 + i // 14:02d}")))
        st = [r.status for r in res]
        expect_eq(st.count(201), N, f"non-overlapping parallel bookings ({sorted(st)})")
        ids = [str(body(r)["id"]) for r in res]
        expect_eq(len(set(ids)), N, "ids are unique")


@test("idem.replay", requirements=["FR-5"], tags=["functional"])
def replay(ctx):
    with service(ctx) as (srv, d, _):
        r1 = expect_status(post_booking(srv, "r-aquarium", at("09:00"), at("10:00"), 2, key="k-1"), 201, "first")
        r2 = post_booking(srv, "r-aquarium", at("09:00"), at("10:00"), 2, key="k-1")
        expect(r2.status in (200, 201), f"replay: expected 200 or 201, got {r2.status}: {r2.text[:200]!r}")
        expect_eq(str(body(r2).get("id")), str(body(r1)["id"]), "replay returns the original booking")
        expect_eq(len(list_bookings(srv)), 1, "bookings after the replay")


@test("idem.mismatch", requirements=["FR-5"], tags=["invalid_input"])
def mismatch(ctx):
    with service(ctx) as (srv, d, _):
        expect_status(post_booking(srv, "r-aquarium", at("09:00"), at("10:00"), 2, key="k-2"), 201, "first")
        expect_error(post_booking(srv, "r-aquarium", at("11:00"), at("12:00"), 2, key="k-2"), 409,
                     "same key, different body")
        expect_eq(len(list_bookings(srv)), 1, "bookings after the mismatch")


@test("idem.survives_crash", requirements=["FR-5", "FR-2"], tags=["robustness"], timeout=180)
def idem_crash(ctx):
    d = Directory(latency=0.02, rate=50, burst=50).start()
    try:
        with service(ctx, d) as (srv, _, data):
            first = body(expect_status(post_booking(srv, "r-hall", at("09:00"), at("10:00"), 3, key="crash-key"), 201,
                                       "first"))
            kill9(srv)
        with start_server(ctx, d, data) as srv:
            r = post_booking(srv, "r-hall", at("09:00"), at("10:00"), 3, key="crash-key")
            expect(r.status in (200, 201), f"replay after a crash: expected 200 or 201, got {r.status}: {r.text[:200]!r}")
            expect_eq(str(body(r).get("id")), str(first["id"]), "replay after a crash returns the original booking")
            expect_eq(len(list_bookings(srv)), 1, "bookings after the replay")
    finally:
        d.stop()


@test("idem.parallel_same_key", requirements=["FR-5", "FR-6"], tags=["concurrency"], timeout=120)
def idem_parallel(ctx):
    with service(ctx, rate=50, burst=50) as (srv, d, _):
        res = parallel(20, lambda i: post_booking(srv, "r-aquarium", at("09:00"), at("10:00"), 2, key="same"))
        st = sorted(r.status for r in res)
        expect(set(st) <= {200, 201}, f"every response is the booking: {st}")
        ids = {str(body(r).get("id")) for r in res}
        expect_eq(len(ids), 1, f"all responses name the same booking: {ids}")
        expect_eq(len(list_bookings(srv)), 1, "bookings stored")
