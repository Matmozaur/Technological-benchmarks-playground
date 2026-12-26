# booking-service — meeting-room booking HTTP service

A small JSON-over-HTTP backend for booking meeting rooms. Clients create rooms,
book them in quarter-hour slots, cancel bookings and ask when a room is free.
Several clients use it at the same time, so it must never double-book a room,
and clients that retry a request must not create duplicates. State lives in
memory only; it is lost when the process stops.

Everything below is black-box tested over HTTP against the process started by
`scripts/run.sh`.

## Interface

- **kind**: `http`
- `scripts/run.sh` starts the server in the foreground. It listens on the TCP
  port given by the environment variable `PORT` (default `8080`), at least on
  `127.0.0.1`, and logs only to stdout/stderr.
- `GET /health` returns `200` once the server accepts requests (any body).
- On `SIGTERM` the server stops and the process exits within 5 seconds.

### Conventions

- Request bodies are JSON objects (UTF-8). Unknown members are ignored. A body
  larger than 64 KiB may be rejected with `413`.
- Every response with a body has `Content-Type: application/json` (a charset
  parameter is allowed). `204` responses have no body.
- An **id** is a positive integer assigned by the server. Rooms and bookings
  have separate id sequences; within each, ids increase in creation order.
  A path id that is not a positive integer (`/rooms/abc`, `/rooms/0`) gives `404`.
- An **instant** is a string `YYYY-MM-DDTHH:MM:SSZ`: a real UTC date and time
  (years 1970–9999, Gregorian leap years), seconds `00` and minutes `00`, `15`,
  `30` or `45`. Responses always use this exact form.
- A **date** is `YYYY-MM-DD`, a real calendar date (years 1970–9999). The UTC
  day `D` is the interval `[D 00:00, D+1 00:00)`.
- Intervals are half-open: a booking `[start, end)` occupies every moment from
  `start` up to but not including `end`. Two bookings **overlap** when
  `a.start < b.end` and `b.start < a.end`, so back-to-back bookings do not overlap.

### Resources

Room: `{"id": 1, "name": "Aquarium", "capacity": 8}`

Booking: `{"id": 1, "room_id": 1, "start": "2027-03-01T09:00:00Z", "end": "2027-03-01T10:30:00Z", "attendees": 5}`

### Endpoints

| Method and path | Success | Description |
| --------------- | ------- | ----------- |
| `POST /rooms` | `201` room | Body `{"name": string, "capacity": integer}` |
| `GET /rooms` | `200` array of rooms | All rooms, by id ascending |
| `GET /rooms/{id}` | `200` room | |
| `POST /bookings` | `201` booking, or `200` on an idempotent replay | Body `{"room_id": integer, "start": instant, "end": instant, "attendees": integer}`; optional header `Idempotency-Key` |
| `GET /bookings` | `200` array of bookings | Optional query parameters `room_id` and `date`; sorted by `start`, then id |
| `GET /bookings/{id}` | `200` booking | |
| `DELETE /bookings/{id}` | `204` | Cancels the booking: it is gone and its time is free again |
| `GET /rooms/{id}/availability?date=D` | `200` availability | Free time in the room on day `D` |

**Rooms.** `name` has 1–64 characters and is not only whitespace. Names are
unique ignoring ASCII letter case: `aquarium` clashes with `Aquarium`. The name
is stored and returned exactly as given. `capacity` is 1–1000.

**Bookings.** `room_id` is a positive integer. `end` is after `start` and at most 8 hours after it; a booking
may cross midnight. `attendees` is 1–1000 and at most the room's capacity. A new
booking must not overlap any existing booking of the same room.

**Listing bookings.** `room_id` keeps the bookings of that room; `date` keeps the
bookings that overlap UTC day `date`. Both may be combined. A `room_id` that is
not a positive integer or a `date` that is not a valid date gives `400`; a
well-formed `room_id` of a room that does not exist gives `404`.

**Availability.** `{"room_id": 1, "date": "2027-03-01", "free": [{"start": "2027-03-01T08:00:00Z", "end": "2027-03-01T09:00:00Z"}, ...]}`.
The business hours of day `D` are `[D 08:00, D 18:00)` UTC. `free` lists the
parts of the business hours that no booking of the room covers, as maximal
intervals (adjacent free time is merged) sorted by start; it is empty when the
room is fully booked. Bookings that start the day before or end the day after
count for the part that falls in the business hours. A missing or invalid
`date` gives `400`.

**Idempotency.** `POST /bookings` may carry a header `Idempotency-Key` (1–64
visible ASCII characters). The first request with a key that results in `201`
stores the key with that request body and booking. Any later `POST /bookings`
with the same key is not processed again: if its body is the same JSON value
as the stored one (member order and whitespace don't matter), the response is
`200` with the stored booking as it was created (even if it was cancelled
since); otherwise it is `422` with error `idempotency_mismatch`. A request that
fails does not store its key. Keys are kept for the life of the process.

**Concurrency.** Requests may arrive in parallel. The result must be as if they
were processed one at a time: never two overlapping bookings in a room, never
two rooms with clashing names, and parallel requests with the same new
`Idempotency-Key` create exactly one booking.

### Errors

An error response has a status code from the table and the body
`{"error": "<code>", "message": "<any text>"}`.

| Status | `error` | When |
| ------ | ------- | ---- |
| `400` | `bad_request` | The body is not valid JSON or not an object; a required member is missing or has the wrong JSON type (an integer member given `2.5`, `"3"`, `true` or `null`; a string member given a non-string); an invalid query parameter |
| `404` | `not_found` | Unknown path, unknown room or booking id (also the `room_id` of `POST /bookings`) |
| `405` | `method_not_allowed` | A known path with a method it does not support (`404` is also accepted) |
| `409` | `duplicate_name` | `POST /rooms` with a name that clashes with an existing room |
| `409` | `conflict` | `POST /bookings` that overlaps an existing booking; the body also has `"conflicting_id"`: the id of the overlapping booking with the earliest `start` (lowest id on a tie) |
| `422` | `invalid_value` | A member has the right JSON type but breaks a rule above (name length or blank name, capacity range, `room_id` below 1, instant format, end not after start, longer than 8 hours, attendees out of 1–1000, invalid `Idempotency-Key`) |
| `422` | `over_capacity` | `attendees` exceeds the room's capacity |
| `422` | `idempotency_mismatch` | See *Idempotency* |

When a `POST /bookings` request has several problems, the first applicable
check wins, in this order: known `Idempotency-Key` (replay or mismatch), then
`400`, `422 invalid_value`, `404` for the room, `422 over_capacity`, `409 conflict`.
For `POST /rooms` the order is `400`, `422 invalid_value`, `409 duplicate_name`.
A failing request changes nothing.

## Requirements

- **FR-1** (MUST) Creates, lists and gets rooms with the validation and case-insensitive name uniqueness defined in *Rooms*.
- **FR-2** (MUST) Creates, gets, lists (with the `room_id` and `date` filters and the defined order) and cancels bookings, enforcing the instant, duration and capacity rules.
- **FR-3** (MUST) Rejects a booking that overlaps an existing booking of the same room (half-open intervals) with `409 conflict` and the correct `conflicting_id`; cancelled bookings free their time.
- **FR-4** (MUST) Reports the free time of a room in the business hours of a day as defined in *Availability*.
- **FR-5** (SHOULD) Honours `Idempotency-Key` on `POST /bookings` exactly as defined.
- **FR-6** (MUST) Stays consistent under parallel requests as defined in *Concurrency*.
- **IR-1** (MUST) Status codes, error bodies, error precedence and content types exactly as defined.
- **IR-2** (MUST) Starts with `scripts/run.sh` on `$PORT`, answers `GET /health`, survives malformed requests and exits within 5 s of `SIGTERM`.
- **NFR-1** (SHOULD) With 100 rooms and 20,000 bookings stored, sustains at least 500 requests/s of mixed reads and writes from 16 parallel clients without errors, with memory under 300 MB.
