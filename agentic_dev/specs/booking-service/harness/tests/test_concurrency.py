from harness_lib import expect, expect_eq, test

from _common import at, body_json, get_list, make_room, parallel, post_booking

N = 32


def statuses(results):
    errs = [r for r in results if isinstance(r, Exception) or r is None]
    expect(not errs, f"client errors: {errs[:3]!r}")
    return [r.status for r in results]


@test("concurrency.no_double_booking", requirements=["FR-6", "FR-3"], tags=["concurrency"], timeout=180)
def no_double_booking(ctx):
    with ctx.server() as srv:
        rid = make_room(srv, "Hot", 50)["id"]
        for rnd in range(5):
            h = 8 + 2 * rnd   # rounds never overlap each other

            def go(i, h=h):   # every request overlaps every other: all contain h:15..h+1:00
                return post_booking(srv, rid, at(f"{h:02d}:{(i % 2) * 15:02d}"), at(f"{h + 1:02d}:{(i % 3) * 15:02d}"))

            st = statuses(parallel(N, go))
            expect_eq(st.count(201), 1, f"round {rnd}: winners among {N} overlapping requests (statuses {sorted(st)})")
            expect_eq(st.count(409), N - 1, f"round {rnd}: conflicts")
        expect_eq(len(get_list(srv, "/bookings")), 5, "bookings stored")


@test("concurrency.unique_room_names", requirements=["FR-6", "FR-1"], tags=["concurrency"], timeout=120)
def unique_names(ctx):
    with ctx.server() as srv:
        names = ["Race", "race", "RACE", "rAcE"]
        st = statuses(parallel(N, lambda i: srv.post("/rooms", json={"name": names[i % 4], "capacity": 5})))
        expect_eq(st.count(201), 1, f"winners among {N} clashing names (statuses {sorted(st)})")
        expect_eq(len(get_list(srv, "/rooms")), 1, "rooms stored")


@test("concurrency.same_idempotency_key", requirements=["FR-6", "FR-5"], tags=["concurrency"], timeout=120)
def same_key(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        res = parallel(N, lambda i: post_booking(srv, rid, at("09:00"), at("10:00"), 2, key="parallel"))
        st = statuses(res)
        expect(set(st) <= {200, 201}, f"every response is 201 or a 200 replay: {sorted(st)}")
        expect_eq(st.count(201), 1, "requests that created the booking")
        ids = {body_json(r, "response").get("id") for r in res}
        expect_eq(len(ids), 1, f"all responses name the same booking: {ids}")
        expect_eq(len(get_list(srv, "/bookings")), 1, "bookings stored")


@test("concurrency.parallel_distinct_ids", requirements=["FR-6", "FR-2"], tags=["concurrency"], timeout=120)
def distinct_ids(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        res = parallel(N, lambda i: post_booking(srv, rid, f"2027-04-{i % 28 + 1:02d}T{8 + i // 28:02d}:00:00Z",
                                                 f"2027-04-{i % 28 + 1:02d}T{9 + i // 28:02d}:00:00Z"))
        st = statuses(res)
        expect_eq(st.count(201), N, f"non-overlapping parallel bookings succeed: {sorted(st)}")
        ids = [body_json(r, "booking")["id"] for r in res]
        expect_eq(len(set(ids)), N, "ids are unique")
        expect_eq(len(get_list(srv, "/bookings")), N, "bookings stored")
