from harness_lib import expect, expect_eq, test

from _common import DAY, at, body_json, expect_error, free_of, make_booking, make_room

FULL = [(at("08:00"), at("18:00"))]


@test("availability.empty_room", requirements=["FR-4"], tags=["functional"])
def empty_room(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        r = srv.get(f"/rooms/{rid}/availability?date={DAY}")
        expect_eq(r.status, 200, "status")
        data = body_json(r, "availability")
        expect_eq((data.get("room_id"), data.get("date")), (rid, DAY), "room_id and date")
        expect_eq(data.get("free"), [{"start": at("08:00"), "end": at("18:00")}], "free")


@test("availability.merged_and_sorted", requirements=["FR-4"], tags=["functional"])
def merged(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        for s, e in (("13:00", "14:00"), ("10:00", "11:00"), ("09:00", "10:00"), ("16:45", "17:00")):
            make_booking(srv, rid, at(s), at(e))
        want = [(at("08:00"), at("09:00")), (at("11:00"), at("13:00")), (at("14:00"), at("16:45")),
                (at("17:00"), at("18:00"))]
        expect_eq(free_of(srv, rid), want, "free intervals")


@test("availability.business_hours_only", requirements=["FR-4"], tags=["edge_case"])
def business_hours(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        make_booking(srv, rid, at("06:00"), at("08:00"))
        make_booking(srv, rid, at("18:00"), at("20:00"))
        expect_eq(free_of(srv, rid), FULL, "bookings outside business hours")
        make_booking(srv, rid, at("07:00", "2027-03-02"), at("09:30", "2027-03-02"))
        make_booking(srv, rid, at("17:15", "2027-03-02"), at("19:00", "2027-03-02"))
        expect_eq(free_of(srv, rid, "2027-03-02"), [(at("09:30", "2027-03-02"), at("17:15", "2027-03-02"))],
                  "bookings that straddle 08:00 and 18:00")


@test("availability.other_days_and_rooms", requirements=["FR-4"], tags=["edge_case"])
def other_days(ctx):
    with ctx.server() as srv:
        a, b = make_room(srv, "A")["id"], make_room(srv, "B")["id"]
        make_booking(srv, b, at("09:00"), at("17:00"))                                  # other room
        make_booking(srv, a, at("23:45", "2027-02-28"), at("07:45"))                    # day before into DAY
        make_booking(srv, a, at("10:00", "2027-03-02"), at("11:00", "2027-03-02"))      # next day
        expect_eq(free_of(srv, a), FULL, "nothing of room a in the business hours of DAY")
        make_booking(srv, a, at("17:00"), at("01:00", "2027-03-02"))                    # into the next day
        expect_eq(free_of(srv, a), [(at("08:00"), at("17:00"))], "a booking that ends the next day")


@test("availability.fully_booked", requirements=["FR-4"], tags=["edge_case"])
def fully_booked(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        make_booking(srv, rid, at("07:00"), at("13:00"))
        make_booking(srv, rid, at("13:00"), at("18:00"))
        expect_eq(free_of(srv, rid), [], "free")


@test("availability.after_cancel", requirements=["FR-4", "FR-3"], tags=["functional"])
def after_cancel(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        b = make_booking(srv, rid, at("12:00"), at("13:00"))
        expect_eq(free_of(srv, rid), [(at("08:00"), at("12:00")), (at("13:00"), at("18:00"))], "before cancel")
        expect(srv.delete(f"/bookings/{b['id']}").status == 204, "DELETE")
        expect_eq(free_of(srv, rid), FULL, "after cancel")


@test("availability.errors", requirements=["FR-4", "IR-1"], tags=["invalid_input"])
def errors(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        for q in ("", "?date=", "?date=2027-02-30", "?date=01-03-2027", "?day=2027-03-01"):
            expect_error(srv.get(f"/rooms/{rid}/availability{q}"), 400, "bad_request", repr(q))
        expect_error(srv.get(f"/rooms/999/availability?date={DAY}"), 404, "not_found", "unknown room")
        expect_eq(free_of(srv, rid, "2028-02-29"), [(at("08:00", "2028-02-29"), at("18:00", "2028-02-29"))], "leap day")
