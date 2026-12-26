import socket

from harness_lib import expect, expect_eq, test

from _common import (BAD_INPUT, DAY, at, body, cancel, check_booking, expect_error, expect_status, free_of, get_rooms,
                     gone, list_bookings, make_booking, post_booking, service, span)


@test("rooms.list_and_get", requirements=["FR-1"], tags=["functional"])
def rooms_list(ctx):
    with service(ctx) as (srv, d, _):
        rooms = get_rooms(srv)
        expect_eq(set(rooms), {"r-aquarium", "r-booth", "r-hall"}, "room ids")
        a = rooms["r-aquarium"]
        expect_eq((a.get("name"), a.get("capacity"), a.get("open"), a.get("close")),
                  ("Aquarium", 8, "08:00", "18:00"), "r-aquarium fields")
        r = srv.get("/rooms/r-booth", timeout=15)
        expect_status(r, 200, "GET /rooms/r-booth")
        b = body(r)
        expect_eq((b.get("id"), b.get("capacity"), b.get("open"), b.get("close")), ("r-booth", 2, "09:00", "17:00"),
                  "r-booth")
        expect_error(srv.get("/rooms/r-nope", timeout=15), 404, "unknown room")


@test("bookings.create_and_get", requirements=["FR-1"], tags=["functional"])
def create_and_get(ctx):
    with service(ctx) as (srv, d, _):
        b = make_booking(srv, "r-aquarium", at("09:00"), at("10:30"), 5)
        r = srv.get(f"/bookings/{b['id']}")
        expect_status(r, 200, "GET /bookings/{id}")
        check_booking(body(r), "r-aquarium", at("09:00"), at("10:30"), 5, "read back")
        expect_error(srv.get("/bookings/999999"), 404, "unknown booking")


@test("bookings.invalid", requirements=["FR-1", "IR-1"], tags=["invalid_input"])
def invalid(ctx):
    with service(ctx) as (srv, d, _):
        cases = [
            ("r-aquarium", at("09:10"), at("10:00"), 1, "not on a quarter hour"),
            ("r-aquarium", at("09:00"), at("09:00"), 1, "empty"),
            ("r-aquarium", at("10:00"), at("09:00"), 1, "end before start"),
            ("r-aquarium", at("09:00"), at("13:15"), 1, "longer than 4 hours"),
            ("r-aquarium", at("07:45"), at("09:00"), 1, "before opening"),
            ("r-aquarium", at("17:00"), at("18:15"), 1, "after closing"),
            ("r-hall", at("21:00"), at("08:00", "2027-03-02"), 1, "across days"),
            ("r-aquarium", at("09:00"), at("10:00"), 0, "no attendees"),
            ("r-booth", at("10:00"), at("11:00"), 3, "over capacity"),
            ("r-aquarium", "tomorrow", at("10:00"), 1, "unparseable time"),
        ]
        for room, s, e, n, what in cases:
            expect_error(post_booking(srv, room, s, e, n), BAD_INPUT, what)
        for bad in ({"room": "r-aquarium", "start": at("09:00"), "end": at("10:00")},
                    {"room": "r-aquarium", "start": at("09:00"), "end": at("10:00"), "attendees": "2"},
                    {"start": at("09:00"), "end": at("10:00"), "attendees": 2}, [], "x"):
            expect_error(srv.post("/bookings", json=bad, timeout=15), BAD_INPUT, f"body {bad!r}")
        expect_error(srv.post("/bookings", body="{nope", headers={"Content-Type": "application/json"}), BAD_INPUT,
                     "malformed JSON")
        expect_eq(list_bookings(srv), [], "nothing was booked")
        make_booking(srv, "r-aquarium", at("14:00"), at("18:00"), 8)     # 4 hours, full room, until closing
        make_booking(srv, "r-booth", at("09:00"), at("09:15"), 2)


@test("bookings.unknown_room", requirements=["FR-1"], tags=["invalid_input"])
def unknown_room(ctx):
    with service(ctx) as (srv, d, _):
        expect_error(post_booking(srv, "r-nope", at("09:00"), at("10:00")), 404, "booking an unknown room")
        expect_error(srv.get(f"/rooms/r-nope/free?date={DAY}", timeout=15), 404, "free time of an unknown room")


@test("bookings.overlap", requirements=["FR-1", "FR-6"], tags=["functional"])
def overlap(ctx):
    with service(ctx) as (srv, d, _):
        make_booking(srv, "r-aquarium", at("10:00"), at("11:00"))
        for s, e in (("10:30", "11:30"), ("09:30", "10:15"), ("10:00", "11:00"), ("09:00", "12:00")):
            expect_error(post_booking(srv, "r-aquarium", at(s), at(e)), 409, f"{s}..{e} over 10:00..11:00")
        make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
        make_booking(srv, "r-aquarium", at("11:00"), at("12:00"))
        make_booking(srv, "r-hall", at("10:00"), at("11:00"))


@test("bookings.list_filters", requirements=["FR-1"], tags=["functional"])
def list_filters(ctx):
    with service(ctx) as (srv, d, _):
        late = make_booking(srv, "r-aquarium", at("15:00"), at("16:00"))
        early = make_booking(srv, "r-hall", at("07:00"), at("08:00"))
        mid = make_booking(srv, "r-aquarium", at("10:00"), at("11:00"))
        nxt = make_booking(srv, "r-aquarium", at("10:00", "2027-03-02"), at("11:00", "2027-03-02"))

        def ids(q):
            return [str(b["id"]) for b in list_bookings(srv, q)]

        expect_eq(ids(""), [str(x["id"]) for x in (early, mid, late, nxt)], "all bookings in start order")
        expect_eq(ids("?room=r-aquarium"), [str(x["id"]) for x in (mid, late, nxt)], "room filter")
        expect_eq(ids(f"?from={at('10:30')}&to={at('15:00')}"), [str(mid["id"])], "window [10:30, 15:00)")
        expect_eq(ids(f"?room=r-aquarium&from={at('00:00', '2027-03-02')}"), [str(nxt["id"])], "room and from")
        expect_eq(ids(f"?to={at('08:00')}"), [str(early["id"])], "to only")


@test("bookings.cancel", requirements=["FR-1"], tags=["functional"])
def cancel_booking(ctx):
    with service(ctx) as (srv, d, _):
        keep = make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
        b = make_booking(srv, "r-aquarium", at("10:00"), at("11:00"))
        cancel(srv, b["id"])
        expect(gone(srv, b["id"]), "a cancelled booking is gone or marked cancelled")
        expect_eq([str(x["id"]) for x in list_bookings(srv)], [str(keep["id"])], "active bookings after cancel")
        make_booking(srv, "r-aquarium", at("10:00"), at("11:00"))
        expect_error(srv.delete("/bookings/999999"), 404, "cancel an unknown booking")


@test("free.merged_within_hours", requirements=["FR-1"], tags=["functional"])
def free_time(ctx):
    with service(ctx) as (srv, d, _):
        expect_eq(free_of(srv, "r-booth"), span(("09:00", "17:00")), "empty booth (09-17)")
        for s, e in (("13:00", "14:00"), ("10:00", "11:00"), ("09:00", "10:00"), ("16:45", "17:00")):
            make_booking(srv, "r-booth", at(s), at(e))
        make_booking(srv, "r-booth", at("10:00", "2027-03-02"), at("12:00", "2027-03-02"))   # other day
        make_booking(srv, "r-aquarium", at("11:00"), at("13:00"))                            # other room
        expect_eq(free_of(srv, "r-booth"), span(("11:00", "13:00"), ("14:00", "16:45")), "booth after bookings")
        r = srv.get(f"/rooms/r-booth/free?date={DAY}", timeout=15)
        data = body(r)
        if isinstance(data, dict):
            expect_eq((data.get("room"), data.get("date")), ("r-booth", DAY), "room and date in the free-time answer")


@test("free.fully_booked_and_bad_date", requirements=["FR-1", "IR-1"], tags=["edge_case"])
def free_edges(ctx):
    with service(ctx) as (srv, d, _):
        make_booking(srv, "r-booth", at("09:00"), at("13:00"))
        make_booking(srv, "r-booth", at("13:00"), at("17:00"))
        expect_eq(free_of(srv, "r-booth"), [], "fully booked")
        for q in ("", "?date=2027-02-30", "?date=soon"):
            expect_error(srv.get(f"/rooms/r-booth/free{q}", timeout=15), BAD_INPUT, f"free time with {q!r}")


@test("http.health_and_errors", requirements=["IR-1"], tags=["functional"])
def health_and_errors(ctx):
    with service(ctx) as (srv, d, _):
        expect_status(srv.get("/health"), 200, "GET /health")
        for path in ("/nope", "/rooms/r-aquarium/nope", "/bookingz"):
            expect_error(srv.get(path, timeout=15), 404, f"GET {path}")
        r = srv.get("/bookings/999999")
        ct = r.headers.get("content-type", "")
        expect(ct.split(";")[0].strip().lower() == "application/json", f"error Content-Type {ct!r}")


def _raw(srv, payload: bytes) -> None:
    with socket.create_connection((srv.host, srv.port), timeout=5) as s:
        s.sendall(payload)
        s.shutdown(socket.SHUT_WR)
        try:
            while s.recv(65536):
                pass
        except OSError:
            pass


@test("robust.malformed_requests", requirements=["IR-1"], tags=["robustness"], timeout=120)
def malformed(ctx):
    with service(ctx) as (srv, d, _):
        b = make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
        for payload in (b"\x00\xff garbage\r\n\r\n", b"GET\r\n\r\n",
                        b"POST /bookings HTTP/1.1\r\nHost: x\r\nContent-Length: 90\r\n\r\n{\"room\"",
                        b"GET /rooms HTTP/1.1\r\nHost: x\r\nX: " + b"a" * 100_000):
            _raw(srv, payload)
            expect(srv.alive(), f"server died on {payload[:30]!r}\n{srv.logs()}")
        r = srv.post("/bookings", body="[" * 50_000 + "]" * 50_000, headers={"Content-Type": "application/json"},
                     timeout=20)
        expect(r.status in (400, 413, 422) or r.status == 0, f"deeply nested JSON: got {r.status}")
        r = srv.post("/bookings", body='{"room": "' + "x" * 2_000_000 + '"}', headers={"Content-Type": "application/json"},
                     timeout=20)
        expect(r.status in (400, 404, 413, 422) or r.status == 0, f"2 MB body: got {r.status}")
        expect(srv.alive(), "server died on malformed requests\n" + srv.logs())
        expect_status(srv.get(f"/bookings/{b['id']}"), 200, "data kept after malformed requests")


@test("robust.sigterm", requirements=["IR-1"], tags=["robustness"])
def sigterm(ctx):
    with service(ctx) as (srv, d, _):
        make_booking(srv, "r-aquarium", at("09:00"), at("10:00"))
        info = srv.stop(grace_s=10.0)
        expect(info["graceful"], f"server did not exit within 10 s of SIGTERM: {info}")
