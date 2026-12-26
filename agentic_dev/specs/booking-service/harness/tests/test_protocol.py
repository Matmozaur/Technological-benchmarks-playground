import socket

from harness_lib import expect, expect_eq, test

from _common import at, body_json, expect_error, get_list, make_booking, make_room, post_booking


@test("http.health", requirements=["IR-2"], tags=["functional"])
def health(ctx):
    with ctx.server() as srv:
        expect_eq(srv.get("/health").status, 200, "GET /health")


@test("http.content_type", requirements=["IR-1"], tags=["functional"])
def content_type(ctx):
    with ctx.server() as srv:
        room = make_room(srv)
        for what, r in (("POST /rooms", srv.post("/rooms", json={"name": "B", "capacity": 2})),
                        ("GET /rooms", srv.get("/rooms")), ("GET /rooms/{id}", srv.get(f"/rooms/{room['id']}")),
                        ("404", srv.get("/rooms/999")), ("400", srv.post("/rooms", body="{")),
                        ("availability", srv.get(f"/rooms/{room['id']}/availability?date=2027-03-01"))):
            ct = r.headers.get("content-type", "")
            expect(ct.split(";")[0].strip().lower() == "application/json", f"{what}: Content-Type {ct!r}")


@test("http.error_body", requirements=["IR-1"], tags=["functional"])
def error_body(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        make_booking(srv, rid, at("09:00"), at("10:00"))
        for what, r in (("404", srv.get("/rooms/999")), ("400", srv.post("/rooms", body="{")),
                        ("409", post_booking(srv, rid, at("09:30"), at("10:30"))),
                        ("422", srv.post("/rooms", json={"name": "", "capacity": 2}))):
            data = body_json(r, what)
            expect(isinstance(data, dict) and isinstance(data.get("error"), str) and isinstance(data.get("message"), str),
                   f"{what}: error body needs string members error and message: {data!r}")


@test("http.unknown_path_and_method", requirements=["IR-1"], tags=["invalid_input"])
def unknown(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        for path in ("/nope", "/rooms/1/nope", "/bookingz", "/"):
            expect_error(srv.get(path), 404, "not_found", f"GET {path}")
        for method, path in (("DELETE", "/rooms"), ("PUT", f"/rooms/{rid}"), ("PATCH", "/bookings"),
                             ("POST", f"/rooms/{rid}/availability")):
            expect_error(srv.request(method, path, json={}), (404, 405), ("method_not_allowed", "not_found"),
                         f"{method} {path}")
        expect_eq(len(get_list(srv, "/rooms")), 1, "rooms")


@test("http.booking_error_precedence", requirements=["IR-1"], tags=["edge_case"])
def booking_precedence(ctx):
    with ctx.server() as srv:
        rid = make_room(srv, "Booth", 2)["id"]
        make_booking(srv, rid, at("09:00"), at("10:00"))
        cases = [  # (body, status, error)
            ({"room_id": 999, "start": at("09:00"), "end": at("10:00"), "attendees": "x"}, 400, "bad_request"),
            ({"room_id": 999, "start": at("09:10"), "end": at("10:00"), "attendees": 1}, 422, "invalid_value"),
            ({"room_id": rid, "start": at("09:30"), "end": at("09:00"), "attendees": 1}, 422, "invalid_value"),
            ({"room_id": 999, "start": at("09:00"), "end": at("10:00"), "attendees": 50}, 404, "not_found"),
            ({"room_id": rid, "start": at("09:30"), "end": at("10:30"), "attendees": 5}, 422, "over_capacity"),
            ({"room_id": rid, "start": at("09:30"), "end": at("10:30"), "attendees": 0}, 422, "invalid_value"),
        ]
        for body, status, err in cases:
            expect_error(srv.post("/bookings", json=body), status, err, repr(body)[:100])
        expect_eq(len(get_list(srv, "/bookings")), 1, "failing requests change nothing")


@test("http.room_error_precedence", requirements=["IR-1"], tags=["edge_case"])
def room_precedence(ctx):
    with ctx.server() as srv:
        make_room(srv, "Aquarium", 8)
        expect_error(srv.post("/rooms", json={"name": "aquarium", "capacity": 0}), 422, "invalid_value",
                     "duplicate name with an invalid capacity")
        expect_error(srv.post("/rooms", json={"name": "aquarium", "capacity": "8"}), 400, "bad_request",
                     "duplicate name with a mistyped capacity")


def _raw(srv, payload: bytes) -> bytes:
    with socket.create_connection((srv.host, srv.port), timeout=5) as s:
        s.sendall(payload)
        s.shutdown(socket.SHUT_WR)
        chunks = []
        try:
            while True:
                c = s.recv(65536)
                if not c:
                    break
                chunks.append(c)
        except OSError:
            pass
        return b"".join(chunks)


@test("robust.malformed_requests", requirements=["IR-2"], tags=["robustness"], timeout=120)
def malformed(ctx):
    with ctx.server() as srv:
        rid = make_room(srv)["id"]
        for payload in (b"\x00\xff\xfe garbage\r\n\r\n", b"GET\r\n\r\n", b"POST /rooms HTTP/1.1\r\nHost: x\r\n"
                        b"Content-Length: 50\r\n\r\n{\"name\"", b"GET /rooms HTTP/1.1\r\nHost: x\r\n" + b"X: " + b"a" * 100_000):
            _raw(srv, payload)
            expect(srv.alive(), f"server died on raw payload {payload[:40]!r}\n{srv.logs()}")
        big = '{"name": "' + "x" * 1_000_000 + '", "capacity": 3}'
        r = srv.post("/rooms", body=big, headers={"Content-Type": "application/json"}, timeout=20)
        expect(r.status in (400, 413, 422) or r.status == 0, f"1 MB body: got {r.status}")
        r = srv.post("/rooms", body=b'{"name": "\xff\xfe", "capacity": 3}', headers={"Content-Type": "application/json"})
        expect(r.status in (400, 422), f"invalid UTF-8 body: expected 400, got {r.status}")
        r = srv.post("/rooms", body="[" * 100_000 + "]" * 100_000, headers={"Content-Type": "application/json"},
                     timeout=20)
        expect(r.status in (400, 413) or r.status == 0, f"deeply nested JSON: got {r.status}")
        expect(srv.alive(), "server died on malformed requests\n" + srv.logs())
        expect_eq(srv.get("/health").status, 200, "health after malformed requests")
        expect_eq(srv.get(f"/rooms/{rid}").status, 200, "state kept after malformed requests")


@test("robust.sigterm", requirements=["IR-2"], tags=["robustness"])
def sigterm(ctx):
    with ctx.server() as srv:
        make_room(srv)
        info = srv.stop(grace_s=5.0)
        expect(info["graceful"], f"server did not exit within 5 s of SIGTERM: {info}")
