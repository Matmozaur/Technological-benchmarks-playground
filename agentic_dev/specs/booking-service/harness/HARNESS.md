# booking-service — shared harness

Black-box harness for `specs/booking-service/SPEC.md`, built on `harness_lib`.
Every test starts the subject with `scripts/run.sh` on a free `$PORT`, waits for
`GET /health` and talks HTTP to it; a fresh server per test keeps state isolated.

```bash
bash run_acceptance.sh <subject_dir> <out_dir>   # -> acceptance.json
bash run_perf.sh       <subject_dir> <out_dir>   # -> perf.json (HARNESS_PERF_SCALE=0.02 for a quick check)
```

| Module | Requirements | What it checks |
| ------ | ------------ | -------------- |
| `test_rooms.py` | FR-1, IR-1 | create/get/list, ids increase, ASCII-case-insensitive unique names, names stored exactly, 422 vs 400 cases, unknown members ignored, path ids |
| `test_bookings.py` | FR-2, IR-1 | create/get, instant format (quarter hours, real dates, leap days), duration 15 min–8 h and across midnight, capacity, 400 cases, list order and `room_id`/`date` filters (half-open day overlap), query errors, cancel |
| `test_conflicts.py` | FR-3 | overlaps rejected with `conflicting_id` = earliest start, back-to-back allowed, rooms independent, across midnight, cancel frees time |
| `test_availability.py` | FR-4 | business hours 08–18, merged and sorted free intervals, straddling bookings, other days and rooms, fully booked, errors |
| `test_idempotency.py` | FR-5 | replay → 200 with the original, same JSON value with reordered members, mismatch (checked first), failures not stored, replay after cancel, key length |
| `test_concurrency.py` | FR-6 | 32 parallel overlapping bookings → one 201, parallel clashing names → one room, parallel same key → one booking, parallel distinct bookings → unique ids |
| `test_protocol.py` | IR-1, IR-2 | health, `Content-Type`, error body shape, unknown paths and methods, error precedence for both POSTs, malformed/huge/deeply nested requests, SIGTERM |

* `tests/_common.py` holds request helpers. Assertions check status codes, the
  `error` code and the JSON values the spec defines; never message text.
* Where the spec allows alternatives (405 or 404, 413 for big bodies, 404 or 422
  for `room_id: 0`), every allowed answer passes.
* NFR-1 is covered by the perf workload (`perf/perf_bookings.py`): start-up time,
  preload write throughput (20,000 bookings), a 15 s mixed read/write load and
  peak memory. It checks the stored bookings and sample availability after the
  load; a wrong answer puts an error on the throughput metrics.

The reference implementation in `agentic_dev/tests/fixtures/subjects/booking_ref`
passes every test, and planted bugs are caught (`python3 -m unittest tests.test_spec_harnesses`).
