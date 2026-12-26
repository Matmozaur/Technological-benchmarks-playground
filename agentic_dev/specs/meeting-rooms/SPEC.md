# meeting-rooms — room booking backend

We need a backend for booking meeting rooms. Rooms are owned by the company
directory (another team's service); bookings are ours and must never be lost.
Expect many clients at once and clients that retry.

## Interface

- **kind**: `http`
- `scripts/run.sh` starts the server. Environment:
  - `PORT` — port to listen on (default `8080`)
  - `DATA_DIR` — where we keep our data (create it if missing)
  - `DIRECTORY_URL` — base URL of the room directory, e.g. `http://127.0.0.1:9000`
- `GET /health` → `200` when we accept requests, whether or not the directory is up.
- Stop cleanly on `SIGTERM`.
- JSON in, JSON out. Times are UTC ISO 8601 (`2027-03-01T09:00:00Z`).
  Errors: `{"error": "<what went wrong>"}` with `400` (bad input), `404`,
  `409` (conflict) or `503` (directory needed but unavailable).

### Our API

| Endpoint | |
| --- | --- |
| `GET /rooms` | rooms from the directory: `id`, `name`, `capacity`, `open`, `close` |
| `GET /rooms/{id}` | one room |
| `GET /rooms/{id}/free?date=YYYY-MM-DD` | `{"room": id, "date": date, "free": [{"start", "end"}, ...]}`: free time within the room's opening hours that day |
| `POST /bookings` | body `{"room", "start", "end", "attendees"}` → `201` with the booking (`id` plus those fields) |
| `GET /bookings` | optional `room`, `from`, `to`: bookings overlapping `[from, to)`, in start order |
| `GET /bookings/{id}` | one booking |
| `DELETE /bookings/{id}` | cancel |

A booking is on 15-minute boundaries, at most 4 hours, inside the room's
opening hours on one day, for 1 to `capacity` attendees, and doesn't overlap
another booking of the room (back to back is fine).

Clients retry: a `POST /bookings` with an `Idempotency-Key` header that we have
already seen returns the original booking and creates nothing, even across
restarts. The same key with a different body is a `409`.

### The directory (not ours)

- `GET /rooms` → `[{"id": "r-aquarium", "name": "Aquarium", "capacity": 8, "open": "08:00", "close": "18:00"}, ...]` (hours in UTC)
- `GET /rooms/{id}` → one room, or `404`
- Responses carry `ETag` and `Cache-Control: max-age=N`; `If-None-Match` gets a `304` when nothing changed.
- It is slow (a few hundred ms) and rate-limited to a few requests per second;
  over the limit it answers `429` with `Retry-After` (seconds). Sometimes it is
  down (`5xx` or no connection). Rooms change: capacity, hours, rooms removed.

## Requirements

- **FR-1** (MUST) Rooms, bookings and free time as described; invalid bookings are `400`, unknown rooms and bookings `404`, overlaps `409`.
- **FR-2** (MUST) A booking we answered with `201` survives a restart and a crash (`kill -9` at any moment) with the same `DATA_DIR`; so do cancellations. Booking ids are never reused.
- **FR-3** (MUST) Use the directory's caching headers: don't call it while data is fresh, revalidate with `If-None-Match` after. Concurrent requests that need the same directory data cause one directory call, not many.
- **FR-4** (MUST) Our endpoints don't fail because the directory is slow, rate-limiting or down: use the last data we have, however old. `503` only when we have none for that room. Changes in the directory show up once our copy has expired.
- **FR-5** (SHOULD) Idempotent retries as described.
- **FR-6** (MUST) No double booking, however many clients book at once.
- **IR-1** (MUST) Endpoints, environment, health check, error format and status codes as described; malformed requests never take the server down.
- **NFR-1** (SHOULD) With 20,000 bookings stored: a few hundred requests per second from 16 clients, a restart that is back up within a few seconds, and few directory calls.
