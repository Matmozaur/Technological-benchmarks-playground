# meeting-rooms — shared harness

Black-box harness for `specs/meeting-rooms/SPEC.md`, built on `harness_lib`.
Every test starts a fresh fake directory (`directory_mock.py`: latency, rate
limit with `429` + `Retry-After`, ETag/`max-age`, outages, room changes, and a
log of every call it receives) and runs the subject with its own `DATA_DIR`.
Crash tests `kill -9` the subject's process group and restart it on the same `DATA_DIR`.

```bash
bash run_acceptance.sh <subject_dir> <out_dir>   # -> acceptance.json
bash run_perf.sh       <subject_dir> <out_dir>   # -> perf.json (HARNESS_PERF_SCALE=0.02 for a quick check)
```

| Module | Requirements | What it checks |
| ------ | ------------ | -------------- |
| `test_api.py` | FR-1, IR-1 | rooms from the directory, booking rules (quarter hours, 4 h, opening hours, one day, capacity), unknown rooms, overlaps and back to back, list filters and order, cancel, free time, error format, malformed requests, SIGTERM |
| `test_persistence.py` | FR-2 | restart keeps bookings and cancellations, no confirmed booking lost when killed during parallel writes, cancellation survives a crash, ids never reused, `DATA_DIR` created and isolated |
| `test_cache.py` | FR-3, FR-4 | no calls while fresh, `If-None-Match` revalidation, a `304` renews the data, changes and removals show up after expiry, stale data on `5xx`/unreachable/`429`, `503` only without data and recovery afterwards, start-up without a directory, one call for 30 concurrent misses (cold and expired), a rate-limited cold burst (200 or 503, no hammering, recovery) |
| `test_concurrency.py` | FR-5, FR-6 | 32 parallel overlapping bookings → one wins, parallel distinct bookings, idempotent replay, mismatch `409`, replay after a crash, parallel same key |

SPEC.md is deliberately terse; `tests/_common.py` accepts every reasonable
reading of what it leaves open: ids may be numbers or strings, times are compared
as instants, a cancelled booking may disappear or be marked cancelled, `DELETE`
may answer `200` or `204`, invalid input may be `400` or `422`, the free-time
answer may be the object or just the list.

NFR-1 is covered by `perf/perf_rooms.py`: start-up, durable write throughput
(20,000 bookings), a 15 s mixed load with the number of directory calls it took,
restart time with the full `DATA_DIR`, and peak memory. Booking counts before and
after the restart and sample free time are validated; a wrong answer puts an
error on the throughput metrics.

The reference implementation in `agentic_dev/tests/fixtures/subjects/meetingrooms_ref`
passes every test, and planted bugs are caught (`python3 -m unittest tests.test_spec_harnesses`).
