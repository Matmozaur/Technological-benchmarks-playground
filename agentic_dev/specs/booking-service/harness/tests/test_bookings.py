from harness_lib import expect, expect_eq, test

from _common import at, body_json, expect_error, get_list, make_booking, make_room, post_booking


@test("bookings.create_and_get", requirements=["FR-2"], tags=["functional"])
def create_and_get(ctx):
    with ctx.server() as srv:
        room = make_room(srv, "Aquarium", 8)
        b = make_booking(srv, room["id"], at("09:00"), at("10:30"), 5)
        expect(b["id"] >= 1, f"ids are positive: {b!r}")
        want = {"room_id": room["id"], "start": at("09:00"), "end": at("10:30"), "attendees": 5}
        expect_eq({k: b.get(k) for k in want}, want, "created booking")
        r = srv.get(f"/bookings/{b['id']}")
        expect_eq(r.status, 200, "GET /bookings/{id} status")
        expect_eq(body_json(r, "GET /bookings/{id}"), b, "GET /bookings/{id} body")
        expect_error(srv.get("/bookings/999"), 404, "not_found", "unknown booking")


@test("bookings.instant_format", requirements=["FR-2", "IR-1"], tags=["invalid_input"])
def instant_format(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        bad = ["2027-03-01T09:10:00Z", "2027-03-01T09:00:30Z", "2027-02-29T09:00:00Z", "2027-03-01 09:00:00Z",
               "2027-03-01T09:00Z", "2027-03-01T09:00:00+00:00", "2027-03-01T09:00:00", "2027-03-01T24:00:00Z",
               "2027-13-01T09:00:00Z", "2027-03-32T09:00:00Z", "27-03-01T09:00:00Z", "2027-3-1T09:00:00Z",
               "2027-03-01T09:00:00.000Z", "", "tomorrow"]
        for s in bad:
            expect_error(post_booking(srv, rid, s, at("11:00")), 422, "invalid_value", f"start {s!r}")
        expect_eq(get_list(srv, "/bookings"), [], "bookings after rejected requests")
        b = make_booking(srv, rid, "2028-02-29T23:45:00Z", "2028-03-01T00:15:00Z")
        expect_eq((b["start"], b["end"]), ("2028-02-29T23:45:00Z", "2028-03-01T00:15:00Z"), "leap day booking")


@test("bookings.duration_rules", requirements=["FR-2"], tags=["edge_case"])
def duration_rules(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        for s, e in ((at("09:00"), at("09:00")), (at("10:00"), at("09:00")), (at("08:00"), at("16:15")),
                     (at("09:00"), at("09:00", "2027-03-02"))):
            expect_error(post_booking(srv, rid, s, e), 422, "invalid_value", f"{s}..{e}")
        make_booking(srv, rid, at("08:00"), at("16:00"))                       # exactly 8 hours
        make_booking(srv, rid, at("22:00"), at("02:00", "2027-03-02"))         # crosses midnight
        make_booking(srv, rid, at("16:00"), at("16:15"))                       # one quarter hour


@test("bookings.capacity", requirements=["FR-2"], tags=["functional"])
def capacity(ctx):
    with ctx.server() as srv:
        rid = make_room(srv, "Booth", 4)["id"]
        expect_error(post_booking(srv, rid, at("09:00"), at("10:00"), 5), 422, "over_capacity", "5 people in 4 seats")
        for n in (0, -1, 1001):
            expect_error(post_booking(srv, rid, at("09:00"), at("10:00"), n), 422, "invalid_value", f"attendees {n}")
        make_booking(srv, rid, at("09:00"), at("10:00"), 4)


@test("bookings.bad_request", requirements=["IR-1"], tags=["invalid_input"])
def bad_request(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        ok = {"room_id": rid, "start": at("09:00"), "end": at("10:00"), "attendees": 2}
        cases = [{k: v for k, v in ok.items() if k != drop} for drop in ok]
        cases += [dict(ok, room_id=str(rid)), dict(ok, attendees=2.5), dict(ok, attendees="2"), dict(ok, attendees=None),
                  dict(ok, room_id=True), dict(ok, start=900), dict(ok, end=None), dict(ok, start=["x"])]
        for body in cases:
            expect_error(srv.post("/bookings", json=body), 400, "bad_request", repr(body)[:90])
        for raw in ("{", "[]", "nope"):
            expect_error(srv.post("/bookings", body=raw, headers={"Content-Type": "application/json"}),
                         400, "bad_request", f"body {raw!r}")
        expect_eq(get_list(srv, "/bookings"), [], "bookings after rejected requests")


@test("bookings.unknown_room", requirements=["FR-2", "IR-1"], tags=["invalid_input"])
def unknown_room(ctx):
    with ctx.server() as srv:
        make_room(srv)
        expect_error(post_booking(srv, 999, at("09:00"), at("10:00")), 404, "not_found", "room 999")
        expect_error(post_booking(srv, 0, at("09:00"), at("10:00")), (404, 422), ("not_found", "invalid_value"),
                     "room 0")


@test("bookings.list_order", requirements=["FR-2"], tags=["functional"])
def list_order(ctx):
    with ctx.server() as srv:
        a, b = make_room(srv, "A", 5)["id"], make_room(srv, "B", 5)["id"]
        x1 = make_booking(srv, a, at("14:00"), at("15:00"))
        x2 = make_booking(srv, b, at("09:00"), at("10:00"))
        x3 = make_booking(srv, a, at("09:00"), at("09:30"))
        got = [x["id"] for x in get_list(srv, "/bookings")]
        expect_eq(got, [x2["id"], x3["id"], x1["id"]], "GET /bookings ids (start, then id)")
        expect_eq(get_list(srv, "/bookings")[0], x2, "listed booking body")


@test("bookings.list_filters", requirements=["FR-2"], tags=["functional"])
def list_filters(ctx):
    with ctx.server() as srv:
        a, b = make_room(srv, "A", 5)["id"], make_room(srv, "B", 5)["id"]
        prev = make_booking(srv, a, at("22:00", "2027-02-28"), at("01:00"))   # ends on DAY
        on_a = make_booking(srv, a, at("10:00"), at("11:00"))
        on_b = make_booking(srv, b, at("10:00"), at("11:00"))
        late = make_booking(srv, a, at("23:00"), at("02:00", "2027-03-02"))   # starts on DAY
        nxt = make_booking(srv, a, at("09:00", "2027-03-02"), at("10:00", "2027-03-02"))
        edge = make_booking(srv, b, at("20:00", "2027-02-28"), at("00:00"))   # ends exactly at DAY 00:00

        def ids(q):
            return [x["id"] for x in get_list(srv, "/bookings" + q)]

        expect_eq(ids(f"?room_id={a}"), [prev["id"], on_a["id"], late["id"], nxt["id"]], f"?room_id={a}")
        expect_eq(ids("?date=2027-03-01"), [prev["id"], on_a["id"], on_b["id"], late["id"]], "?date=2027-03-01")
        expect_eq(ids(f"?room_id={b}&date=2027-03-01"), [on_b["id"]], "room b on 2027-03-01")
        expect_eq(ids(f"?date=2027-03-02&room_id={a}"), [late["id"], nxt["id"]], "room a on 2027-03-02")
        expect_eq(ids("?date=2027-02-28"), [edge["id"], prev["id"]], "?date=2027-02-28")
        expect_eq(ids("?date=2030-01-01"), [], "a day without bookings")


@test("bookings.list_query_errors", requirements=["FR-2", "IR-1"], tags=["invalid_input"])
def list_query_errors(ctx):
    with ctx.server() as srv:
        make_room(srv)
        for q in ("room_id=abc", "room_id=0", "room_id=-2", "date=2027-13-01", "date=2027-02-29", "date=tomorrow",
                  "date=2027-3-1"):
            expect_error(srv.get("/bookings?" + q), 400, "bad_request", q)
        expect_error(srv.get("/bookings?room_id=999"), 404, "not_found", "room_id=999")


@test("bookings.cancel", requirements=["FR-2"], tags=["functional"])
def cancel(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        keep = make_booking(srv, rid, at("08:00"), at("09:00"))
        gone = make_booking(srv, rid, at("09:00"), at("10:00"))
        r = srv.delete(f"/bookings/{gone['id']}")
        expect_eq(r.status, 204, "DELETE status")
        expect_eq(r.body, b"", "DELETE body")
        expect_error(srv.get(f"/bookings/{gone['id']}"), 404, "not_found", "GET after DELETE")
        expect_error(srv.delete(f"/bookings/{gone['id']}"), 404, "not_found", "second DELETE")
        expect_error(srv.delete("/bookings/abc"), 404, "not_found", "DELETE /bookings/abc")
        expect_eq([x["id"] for x in get_list(srv, "/bookings")], [keep["id"]], "bookings after cancel")
        nb = make_booking(srv, rid, at("10:00"), at("11:00"))
        expect(nb["id"] > gone["id"], f"ids keep increasing after a cancel: {nb['id']} after {gone['id']}")
