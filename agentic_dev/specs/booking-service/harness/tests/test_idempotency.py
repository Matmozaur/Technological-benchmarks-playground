from harness_lib import expect, expect_eq, test

from _common import at, body_json, expect_error, get_list, make_room, post_booking


def created(r, what):
    expect(r.status == 201, f"{what}: expected 201, got {r.status}: {r.text[:300]!r}")
    return body_json(r, what)


@test("idem.replay_returns_original", requirements=["FR-5"], tags=["functional"])
def replay(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        first = created(post_booking(srv, rid, at("09:00"), at("10:00"), 3, key="k-1"), "first request")
        r = post_booking(srv, rid, at("09:00"), at("10:00"), 3, key="k-1")
        expect_eq(r.status, 200, "replay status")
        expect_eq(body_json(r, "replay"), first, "replayed booking")
        expect_eq(len(get_list(srv, "/bookings")), 1, "bookings after the replay")


@test("idem.same_json_value", requirements=["FR-5"], tags=["edge_case"])
def same_value(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        a = f'{{"room_id": {rid}, "start": "{at("09:00")}", "end": "{at("10:00")}", "attendees": 2}}'
        b = f'{{ "attendees":2,"end":"{at("10:00")}",\n "start":"{at("09:00")}", "room_id":{rid} }}'
        hdr = {"Content-Type": "application/json", "Idempotency-Key": "reorder"}
        first = created(srv.post("/bookings", body=a, headers=hdr), "first request")
        r = srv.post("/bookings", body=b, headers=hdr)
        expect_eq(r.status, 200, "replay with reordered members and other whitespace")
        expect_eq(body_json(r, "replay"), first, "replayed booking")


@test("idem.mismatch", requirements=["FR-5"], tags=["invalid_input"])
def mismatch(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        created(post_booking(srv, rid, at("09:00"), at("10:00"), 3, key="k-2"), "first request")
        expect_error(post_booking(srv, rid, at("09:00"), at("10:00"), 4, key="k-2"), 422, "idempotency_mismatch",
                     "same key, other attendees")
        expect_error(post_booking(srv, rid, at("11:00"), at("12:00"), 3, key="k-2"), 422, "idempotency_mismatch",
                     "same key, free slot")
        expect_error(srv.post("/bookings", body="{", headers={"Idempotency-Key": "k-2"}), 422, "idempotency_mismatch",
                     "same key, malformed body (the key is checked first)")
        expect_eq(len(get_list(srv, "/bookings")), 1, "bookings after mismatches")
        created(post_booking(srv, rid, at("11:00"), at("12:00"), 3, key="k-3"), "a new key")


@test("idem.failure_not_stored", requirements=["FR-5"], tags=["edge_case"])
def failure_not_stored(ctx):
    with ctx.server() as srv:
        rid = make_room(srv, "Booth", 2)["id"]
        expect_error(post_booking(srv, rid, at("09:00"), at("10:00"), 3, key="retry"), 422, "over_capacity", "too many")
        created(post_booking(srv, rid, at("09:00"), at("10:00"), 2, key="retry"), "same key after a failure")
        expect_error(post_booking(srv, rid, at("09:30"), at("10:30"), 1, key="other"), 409, "conflict", "conflict")
        created(post_booking(srv, rid, at("10:00"), at("11:00"), 1, key="other"), "same key after a conflict")


@test("idem.replay_after_cancel", requirements=["FR-5"], tags=["edge_case"])
def replay_after_cancel(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        first = created(post_booking(srv, rid, at("09:00"), at("10:00"), 1, key="gone"), "first request")
        expect_eq(srv.delete(f"/bookings/{first['id']}").status, 204, "DELETE")
        r = post_booking(srv, rid, at("09:00"), at("10:00"), 1, key="gone")
        expect_eq(r.status, 200, "replay after cancel")
        expect_eq(body_json(r, "replay"), first, "replayed booking")
        expect_eq(get_list(srv, "/bookings"), [], "the replay does not re-create the booking")


@test("idem.invalid_key", requirements=["FR-5", "IR-1"], tags=["invalid_input"])
def invalid_key(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        expect_error(post_booking(srv, rid, at("09:00"), at("10:00"), key="k" * 65), 422, "invalid_value", "65-char key")
        created(post_booking(srv, rid, at("09:00"), at("10:00"), key="k" * 64), "64-char key")
        expect_eq(len(get_list(srv, "/bookings")), 1, "bookings")
