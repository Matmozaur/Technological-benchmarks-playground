from harness_lib import expect, expect_eq, test

from _common import body_json, expect_error, get_list, make_room


@test("rooms.create_and_get", requirements=["FR-1"], tags=["functional"])
def create_and_get(ctx):
    with ctx.server() as srv:
        room = make_room(srv, "Aquarium", 8)
        expect(room["id"] >= 1, f"ids are positive: {room!r}")
        expect_eq((room.get("name"), room.get("capacity")), ("Aquarium", 8), "created room")
        r = srv.get(f"/rooms/{room['id']}")
        expect_eq(r.status, 200, "GET /rooms/{id} status")
        expect_eq(body_json(r, "GET /rooms/{id}"), room, "GET /rooms/{id} body")


@test("rooms.list_by_id", requirements=["FR-1"], tags=["functional"])
def list_by_id(ctx):
    with ctx.server() as srv:
        expect_eq(get_list(srv, "/rooms"), [], "rooms before any was created")
        made = [make_room(srv, n, c) for n, c in (("Zeta", 4), ("Alpha", 10), ("Mid", 6))]
        ids = [m["id"] for m in made]
        expect(ids == sorted(ids) and len(set(ids)) == 3, f"ids must increase in creation order: {ids}")
        expect_eq(get_list(srv, "/rooms"), made, "GET /rooms (by id ascending)")


@test("rooms.name_unique_ignoring_case", requirements=["FR-1"], tags=["functional"])
def name_unique(ctx):
    with ctx.server() as srv:
        make_room(srv, "Aquarium", 8)
        for clash in ("Aquarium", "aquarium", "AQUARIUM"):
            expect_error(srv.post("/rooms", json={"name": clash, "capacity": 3}), 409, "duplicate_name", clash)
        expect_eq(len(get_list(srv, "/rooms")), 1, "rooms after rejected duplicates")
        make_room(srv, "Aquarium 2", 8)


@test("rooms.name_stored_exactly", requirements=["FR-1"], tags=["edge_case"])
def name_exact(ctx):
    with ctx.server() as srv:
        for name in ("Café Ünïcode", " padded ", "a" * 64, "x"):
            room = make_room(srv, name, 2)
            expect_eq(room["name"], name, "name as stored")
            expect_eq(body_json(srv.get(f"/rooms/{room['id']}"), "get")["name"], name, "name as read back")


@test("rooms.invalid_values", requirements=["FR-1", "IR-1"], tags=["invalid_input"])
def invalid_values(ctx):
    with ctx.server() as srv:
        cases = [{"name": "", "capacity": 3}, {"name": "   ", "capacity": 3}, {"name": "a" * 65, "capacity": 3},
                 {"name": "R", "capacity": 0}, {"name": "R", "capacity": 1001}, {"name": "R", "capacity": -5}]
        for body in cases:
            expect_error(srv.post("/rooms", json=body), 422, "invalid_value", repr(body)[:60])
        expect_eq(get_list(srv, "/rooms"), [], "rooms after rejected requests")
        make_room(srv, "Small", 1)
        make_room(srv, "Big", 1000)


@test("rooms.bad_request", requirements=["IR-1"], tags=["invalid_input"])
def bad_request(ctx):
    with ctx.server() as srv:
        raw = ["{", "not json", "[]", '"Aquarium"', "42", "null", ""]
        for body in raw:
            expect_error(srv.post("/rooms", body=body, headers={"Content-Type": "application/json"}),
                         400, "bad_request", f"body {body!r}")
        typed = [{"capacity": 3}, {"name": "R"}, {"name": "R", "capacity": "3"}, {"name": "R", "capacity": 2.5},
                 {"name": "R", "capacity": True}, {"name": "R", "capacity": None}, {"name": 5, "capacity": 3},
                 {"name": None, "capacity": 3}, {"name": ["R"], "capacity": 3}]
        for body in typed:
            expect_error(srv.post("/rooms", json=body), 400, "bad_request", repr(body))
        expect_eq(get_list(srv, "/rooms"), [], "rooms after rejected requests")


@test("rooms.unknown_ignored_members", requirements=["FR-1"], tags=["edge_case"])
def unknown_members(ctx):
    with ctx.server() as srv:
        r = srv.post("/rooms", json={"name": "Extra", "capacity": 3, "color": "blue", "id": 999})
        expect_eq(r.status, 201, "unknown members are ignored")
        room = body_json(r, "room")
        expect_eq((room["name"], room["capacity"]), ("Extra", 3), "room")


@test("rooms.not_found", requirements=["FR-1", "IR-1"], tags=["invalid_input"])
def not_found(ctx):
    with ctx.server() as srv:
        make_room(srv)
        for path in ("/rooms/999", "/rooms/abc", "/rooms/0", "/rooms/-1", "/rooms/1.5"):
            expect_error(srv.get(path), 404, "not_found", path)
