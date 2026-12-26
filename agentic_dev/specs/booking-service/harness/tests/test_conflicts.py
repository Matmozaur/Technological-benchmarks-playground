from harness_lib import expect_eq, test

from _common import at, expect_error, get_list, make_booking, make_room, post_booking


@test("conflict.overlap_rejected", requirements=["FR-3"], tags=["functional"])
def overlap_rejected(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        existing = make_booking(srv, rid, at("09:00"), at("10:00"))
        for s, e in (("09:30", "10:30"), ("08:30", "09:15"), ("09:00", "10:00"), ("09:15", "09:45"), ("08:00", "12:00")):
            data = expect_error(post_booking(srv, rid, at(s), at(e)), 409, "conflict", f"{s}..{e} over 09:00..10:00")
            expect_eq(data.get("conflicting_id"), existing["id"], f"conflicting_id for {s}..{e}")
        expect_eq(len(get_list(srv, "/bookings")), 1, "bookings after rejected overlaps")


@test("conflict.back_to_back_allowed", requirements=["FR-3"], tags=["edge_case"])
def back_to_back(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        make_booking(srv, rid, at("09:00"), at("10:00"))
        make_booking(srv, rid, at("10:00"), at("11:00"))
        make_booking(srv, rid, at("08:00"), at("09:00"))
        make_booking(srv, rid, at("11:00"), at("11:15"))


@test("conflict.rooms_independent", requirements=["FR-3"], tags=["functional"])
def rooms_independent(ctx):
    with ctx.server() as srv:
        a, b = make_room(srv, "A")["id"], make_room(srv, "B")["id"]
        make_booking(srv, a, at("09:00"), at("10:00"))
        make_booking(srv, b, at("09:00"), at("10:00"))


@test("conflict.earliest_conflicting_id", requirements=["FR-3"], tags=["edge_case"])
def earliest_conflicting_id(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        late = make_booking(srv, rid, at("13:00"), at("14:00"))   # lower id, later start
        mid = make_booking(srv, rid, at("11:00"), at("12:00"))
        early = make_booking(srv, rid, at("09:00"), at("10:00"))
        data = expect_error(post_booking(srv, rid, at("09:45"), at("13:30")), 409, "conflict", "spanning three")
        expect_eq(data.get("conflicting_id"), early["id"], "earliest-starting overlap")
        data = expect_error(post_booking(srv, rid, at("11:30"), at("13:15")), 409, "conflict", "spanning two")
        expect_eq(data.get("conflicting_id"), mid["id"], "earliest-starting overlap")
        data = expect_error(post_booking(srv, rid, at("13:45"), at("15:00")), 409, "conflict", "one overlap")
        expect_eq(data.get("conflicting_id"), late["id"], "the only overlap")


@test("conflict.across_midnight", requirements=["FR-3"], tags=["edge_case"])
def across_midnight(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        night = make_booking(srv, rid, at("22:00"), at("02:00", "2027-03-02"))
        data = expect_error(post_booking(srv, rid, at("01:00", "2027-03-02"), at("03:00", "2027-03-02")), 409, "conflict",
                            "overlaps the night booking")
        expect_eq(data.get("conflicting_id"), night["id"], "conflicting_id")
        make_booking(srv, rid, at("02:00", "2027-03-02"), at("03:00", "2027-03-02"))


@test("conflict.cancel_frees_time", requirements=["FR-3"], tags=["functional"])
def cancel_frees(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        b = make_booking(srv, rid, at("09:00"), at("10:00"))
        expect_eq(srv.delete(f"/bookings/{b['id']}").status, 204, "DELETE status")
        make_booking(srv, rid, at("09:30"), at("10:30"))
