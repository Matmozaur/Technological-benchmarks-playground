# kv-store — in-memory key-value store over HTTP

An in-memory key-value server with per-key versions, compare-and-set,
time-to-live, ordered prefix scans with pagination, atomic batches, multi-get,
Prometheus metrics and snapshots to disk on shutdown. It must stay correct
under heavy concurrency: every operation is linearizable and batches are
all-or-nothing.

Everything below is black-box tested over HTTP through `scripts/run.sh`. Where
this document says *implementation-defined*, any reasonable behaviour is
accepted as long as the server neither crashes nor answers with a 5xx (other
than the specified `507`).

## Interface

- **kind**: `http`
- `scripts/run.sh` starts the server in the foreground (it must `exec` the
  server or otherwise forward signals: the snapshot on `SIGTERM` depends on
  it). HTTP/1.1 with keep-alive, listening on all interfaces on `$PORT`.
- Configuration — environment variables only:

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `PORT` | `8080` | TCP port |
| `DATA_DIR` | `./data` (relative to the workspace root) | directory for snapshots; created if missing; nothing is written elsewhere |
| `MAX_KEYS` | `1000000` | maximum number of live keys (FR-10) |
| `SNAPSHOT_INTERVAL_S` | `0` | if > 0, also snapshot periodically (OR-5); `0` disables |

- `GET /health` → `200 {"status": "ok"}` once the server is ready (snapshot loaded).
- JSON responses use `Content-Type: application/json`; request bodies must be
  sent as `application/json` (media type case-insensitive, parameters ignored),
  otherwise `415`.

### Data model

- A **key** matches `^[A-Za-z0-9._~:-]{1,256}$` and is not `.` or `..`
  (`user:42:name`, `cfg.v2`, `a~b` are valid; `a/b`, `a b`, `ä`, `""` are not).
  Keys are compared and ordered as byte strings.
- A **value** is any JSON string whose UTF-8 encoding is at most 65 536 bytes.
  It is returned exactly as stored (any Unicode, including `\u0000`).
- **Versions.** The store has a single revision counter, 0 for an empty new
  store. Every successful *write request* — a `PUT`, a `DELETE` or a batch —
  increments it by exactly one, and every key written by that request gets the
  new revision as its `version`. Reads and failed requests do not change it.
  The counter is part of every snapshot; after a restart it continues from
  the loaded snapshot's value (the next write gets that value + 1).
- **TTL.** `ttl_ms` (integer 1 – 31 536 000 000) sets
  `expires_at_ms = <server wall clock in Unix ms at the write> + ttl_ms`. A key
  is **expired** once the wall clock reaches `expires_at_ms`; an expired key
  behaves exactly like an absent key for every operation (and does not count
  towards `MAX_KEYS`). A `PUT` without `ttl_ms` (or with `null`) makes the key
  permanent (`expires_at_ms: null`), removing any earlier TTL.

### Endpoints

| Method and path | Purpose | Success |
| --------------- | ------- | ------- |
| `GET /v1/kv/{key}` | read one key | `200` |
| `PUT /v1/kv/{key}` | create or replace, optional TTL and CAS | `200` |
| `DELETE /v1/kv/{key}[?if_version=N]` | delete, optional CAS | `200` |
| `GET /v1/kv?prefix=&limit=&cursor=` | ordered prefix scan | `200` |
| `POST /v1/mget` | read many keys | `200` |
| `POST /v1/batch` | atomic multi-key write | `200` |
| `POST /v1/admin/snapshot` | snapshot now (OR-5) | `200` |
| `GET /metrics` | Prometheus metrics (OR-3) | `200` |
| `GET /health` | readiness | `200` |

A `{key}` that is not a valid key is `400 invalid_key` (if it contains `/`,
`404` is also acceptable). Another method on one of these paths is `405`; any
other path is `404`.

#### `GET /v1/kv/{key}`

`200 {"key": "user:1:name", "value": "Ada", "version": 1, "expires_at_ms": null}`;
absent or expired → `404 not_found`.

#### `PUT /v1/kv/{key}`

Body: `{"value": "<string>", "ttl_ms": <int|null>, "if_version": <int|null>}`
— `value` is required, the other fields are optional, unknown fields are ignored.

- `if_version` (0 ≤ N ≤ 2⁵³−1) makes the write conditional: `0` = the key must
  not exist; `N ≥ 1` = the key's current version must be `N`. On mismatch:
  `409 version_mismatch` with `current_version` (the current version, or `null`
  if the key does not exist) inside the error object; nothing changes.
- Creating a new key while `MAX_KEYS` live keys exist → `507 store_full`
  (replacing an existing key is always allowed).
- `200 {"key": "user:1:name", "version": 3, "created": false, "expires_at_ms": null}`;
  `created` is `true` iff the key did not exist (or was expired) before.

#### `DELETE /v1/kv/{key}`

Optional query parameter `if_version=N` (N ≥ 1): the current version must be
`N`, otherwise `409 version_mismatch` (with `current_version`). Absent or expired
key → `404 not_found`. Success: `200 {"key": "user:2:name", "version": 6}` where
`version` is the revision of this delete.

#### Scan — `GET /v1/kv`

| Parameter | Default | Rule (violations → `400`) |
| --------- | ------- | ------------------------- |
| `prefix` | empty (all keys) | 0–256 characters from the key alphabet (`invalid_key` otherwise) |
| `limit` | `100` | decimal integer 1–1000 (`invalid_request` otherwise) |
| `cursor` | none | a `next_cursor` returned by a previous scan with the same `prefix` |

`200 {"items": [{"key", "value", "version", "expires_at_ms"}, ...], "next_cursor": "<opaque>" | null}`.

Items are the live keys starting with `prefix`, in ascending byte order of the
key. `next_cursor` is `null` when no matching key follows the last item;
otherwise the next page continues strictly after that item. Across the pages
of one scan, keys are strictly ascending; every matching key that exists and is
not modified during the whole scan appears exactly once; keys created, changed
or deleted meanwhile may or may not appear. Using a cursor with a different
`prefix` is implementation-defined.

#### Multi-get — `POST /v1/mget`

Body `{"keys": ["a", "b", ...]}` with 1–1000 valid keys (duplicates allowed).
Response items are in request order:
`{"items": [{"key": "a", "found": true, "value": "x", "version": 4, "expires_at_ms": null}, {"key": "b", "found": false}]}`.

#### Atomic batch — `POST /v1/batch`

Body `{"ops": [...]}` with 1–100 operations; every key at most once per batch:

- `{"op": "put", "key": K, "value": V, "ttl_ms": T, "if_version": N}` — same
  rules as `PUT` (`ttl_ms`, `if_version` optional).
- `{"op": "delete", "key": K, "if_version": N}` — `if_version` (N ≥ 1)
  optional; without it, deleting an absent key is a no-op that still succeeds.

The batch is validated completely first (any invalid op → `400`, nothing
applied). Then either **all** operations are applied atomically under one new
revision, or — if any `if_version` does not match — **none** is, with
`409 version_mismatch` whose error object also carries the failing op's
`index` (0-based), `key` and `current_version`. If the batch would make the
number of live keys exceed `MAX_KEYS`, nothing is applied and the answer is
`507 store_full`. Success:

`200 {"version": 5, "results": [{"key": "user:2:name", "op": "put", "created": true}, {"key": "user:1:email", "op": "delete", "deleted": true}]}`

(results in request order; `deleted` is `false` for a no-op delete). A
successful batch always consumes one revision, even if it changed nothing.

#### Metrics — `GET /metrics`

Prometheus text exposition format (`Content-Type: text/plain`, a `version`
parameter is allowed). It contains at least these samples (other metrics and
`# HELP`/`# TYPE` lines are welcome):

| Sample | Meaning |
| ------ | ------- |
| `kv_keys` | number of live (non-expired) keys; may lag expiry by at most 2 s |
| `kv_version` | current revision |
| `kv_requests_total{op="get"}` … with `op` ∈ `get`, `put`, `delete`, `scan`, `mget`, `batch` | requests received by that endpoint, whatever their outcome; all six present from start |
| `kv_cas_failures_total` | `409 version_mismatch` responses sent |
| `kv_expired_keys_total` | keys removed because their TTL passed |

#### Snapshots

On `SIGTERM` the server stops accepting new requests, completes in-flight
ones, writes a snapshot of every live key (value, version, `expires_at_ms`)
and of the revision counter into `DATA_DIR`, and exits with code 0. On start
it loads the snapshot (if any) before `/health` returns `200`; keys that
expired in the meantime are dropped. Writing a snapshot must be atomic: a
crash while writing never damages the previous snapshot. The file format and
names are free. Data written after the last snapshot may be lost on `SIGKILL`
— this is an in-memory store by design.

`POST /v1/admin/snapshot` (no body needed) writes a snapshot immediately and
answers, once it is on disk, `200 {"keys": <live keys written>, "version": <revision>}`.

### Errors

Every error response has the body
`{"error": {"code": "<error code>", "message": "<free text>", ...}}`:

| Status | `error.code` | When |
| ------ | ------------ | ---- |
| 400 | `invalid_request` | malformed JSON / not an object / invalid UTF-8, missing or wrong-typed field, bad query parameter, bad batch structure (empty, > 100 ops, duplicate key, unknown `op`) or `mget` keys list (empty, > 1000) |
| 400 | `invalid_key` | key or prefix outside the key rules |
| 400 | `invalid_ttl` | `ttl_ms` outside 1 – 31 536 000 000 |
| 404 | `not_found` | key absent or expired; unknown path |
| 405 | `method_not_allowed` | known path, unsupported method |
| 409 | `version_mismatch` | CAS precondition failed (carries `current_version`; in a batch also `index`, `key`) |
| 413 | `payload_too_large` | request body larger than 1 048 576 bytes |
| 413 | `value_too_large` | a value longer than 65 536 bytes (UTF-8) |
| 415 | `unsupported_media_type` | a request with a JSON body sent without `Content-Type: application/json` |
| 507 | `store_full` | the write would exceed `MAX_KEYS` |

`payload_too_large` takes precedence over every other error. When a request
has several other problems, which of the matching errors is reported is
implementation-defined.

### Example session (fresh store; for readability the server clock reads `1798107300000` = 2026-12-24T10:15:00Z throughout)

```
PUT  /v1/kv/user:1:name   {"value": "Ada"}
→ 200 {"key": "user:1:name", "version": 1, "created": true, "expires_at_ms": null}
PUT  /v1/kv/user:1:email  {"value": "ada@example.com"}
→ 200 {"key": "user:1:email", "version": 2, "created": true, "expires_at_ms": null}
GET  /v1/kv/user:1:name
→ 200 {"key": "user:1:name", "value": "Ada", "version": 1, "expires_at_ms": null}
PUT  /v1/kv/user:1:name   {"value": "Ada L.", "if_version": 1}
→ 200 {"key": "user:1:name", "version": 3, "created": false, "expires_at_ms": null}
PUT  /v1/kv/user:1:name   {"value": "X", "if_version": 1}
→ 409 {"error": {"code": "version_mismatch", "message": "...", "current_version": 3}}
PUT  /v1/kv/session:9     {"value": "tok", "ttl_ms": 60000}
→ 200 {"key": "session:9", "version": 4, "created": true, "expires_at_ms": 1798107360000}
GET  /v1/kv?prefix=user:1:&limit=1
→ 200 {"items": [{"key": "user:1:email", "value": "ada@example.com", "version": 2, "expires_at_ms": null}], "next_cursor": "<c1>"}
GET  /v1/kv?prefix=user:1:&limit=1&cursor=<c1>
→ 200 {"items": [{"key": "user:1:name", "value": "Ada L.", "version": 3, "expires_at_ms": null}], "next_cursor": null}
POST /v1/batch  {"ops": [{"op": "put", "key": "user:2:name", "value": "Grace", "if_version": 0}, {"op": "delete", "key": "user:1:email", "if_version": 2}]}
→ 200 {"version": 5, "results": [{"key": "user:2:name", "op": "put", "created": true}, {"key": "user:1:email", "op": "delete", "deleted": true}]}
POST /v1/batch  {"ops": [{"op": "put", "key": "user:3:name", "value": "Linus"}, {"op": "put", "key": "user:1:name", "value": "?", "if_version": 1}]}
→ 409 {"error": {"code": "version_mismatch", "message": "...", "index": 1, "key": "user:1:name", "current_version": 3}}
      (nothing applied: user:3:name does not exist, the revision stays 5)
POST /v1/mget   {"keys": ["user:1:name", "user:1:email", "user:2:name"]}
→ 200 {"items": [{"key": "user:1:name", "found": true, "value": "Ada L.", "version": 3, "expires_at_ms": null}, {"key": "user:1:email", "found": false}, {"key": "user:2:name", "found": true, "value": "Grace", "version": 5, "expires_at_ms": null}]}
DELETE /v1/kv/user:2:name
→ 200 {"key": "user:2:name", "version": 6}
GET  /metrics   (excerpt, within 60 s of the session start)
kv_keys 2
kv_version 6
kv_requests_total{op="get"} 1
kv_requests_total{op="put"} 5
kv_requests_total{op="delete"} 1
kv_requests_total{op="scan"} 2
kv_requests_total{op="mget"} 1
kv_requests_total{op="batch"} 2
kv_cas_failures_total 2
kv_expired_keys_total 0
```

## Requirements

- **FR-1** (MUST) `GET /v1/kv/{key}` returns `key`, `value`, `version` and `expires_at_ms` of a live key, and `404 not_found` for absent or expired keys.
- **FR-2** (MUST) `PUT /v1/kv/{key}` creates or replaces a key and answers `200` with the new `version`, `created` and `expires_at_ms`.
- **FR-3** (MUST) Versions follow the store-wide revision rules exactly: +1 per successful write request (one revision for a whole batch), unchanged by reads and failed requests, and continuing after a restart.
- **FR-4** (MUST) Compare-and-set: `if_version` on `PUT` (`0` = must not exist, `N` = current version must be `N`) and on `DELETE`; a mismatch answers `409 version_mismatch` with `current_version` and changes nothing.
- **FR-5** (MUST) `DELETE /v1/kv/{key}` removes a live key and answers `200` with the delete's revision; absent or expired keys → `404`.
- **FR-6** (MUST) TTL semantics: `ttl_ms` 1 – 31 536 000 000 sets `expires_at_ms`; expired keys behave as absent for every operation; a `PUT` without `ttl_ms` makes the key permanent.
- **FR-7** (MUST) `GET /v1/kv` scans live keys with `prefix` in ascending byte order with `limit` (default 100, max 1000) and opaque cursors, with the pagination guarantees of *Scan*.
- **FR-8** (MUST) `POST /v1/batch` validates all 1–100 operations first, then applies all of them atomically under one revision or none of them (`409` with `index`, `key`, `current_version`; `507` on capacity), with no-op deletes of absent keys.
- **FR-9** (SHOULD) `POST /v1/mget` returns up to 1000 keys in request order with `found` flags, and each `mget` response (like each scan page) reflects the store at a single instant.
- **FR-10** (MUST) Limits: keys follow the key rules (`400 invalid_key`), values over 65 536 UTF-8 bytes are rejected with `413` (error code as in *Errors*), and creating a key beyond `MAX_KEYS` live keys is `507 store_full` while replacing existing keys still works.
- **FR-11** (MUST) On `SIGTERM` the server writes an atomic snapshot of all live keys and the revision counter into `DATA_DIR` and exits 0; on start it loads it before reporting healthy, so values, versions, TTL deadlines and the revision counter survive a restart.
- **IR-1** (MUST) Serves HTTP/1.1 on `$PORT`, answers `GET /health` with `200 {"status": "ok"}` once the snapshot is loaded, and implements the endpoints and JSON shapes exactly as in *Endpoints*.
- **IR-2** (MUST) Errors use the `{"error": {"code", "message", ...}}` body with the status and error codes of *Errors* (`405` for unsupported methods on known paths, `415` for non-JSON bodies).
- **NFR-1** (MUST) Linearizability: every request takes effect atomically at one instant between its arrival and its response; versions observed for a key never decrease; no lost updates (32 clients each performing 200 read-then-CAS increments of one counter end at exactly 6 400 with exactly 6 400 successful CAS writes); once any read has observed one write of a batch, every read that starts later observes all of its writes.
- **NFR-2** (SHOULD) Performance: with 100 000 keys of 100-byte values, 32 concurrent clients running 80 % GET / 20 % PUT on random keys for 30 s get p95 ≤ 25 ms with no errors; with 1 000 000 keys, a scan page of 100 keys for any prefix answers in p95 ≤ 50 ms (cost independent of the store size).
- **NFR-3** (SHOULD) Memory: 1 000 000 keys of about 12 bytes with 100-byte values fit in less than 1 GiB RSS.
- **NFR-4** (SHOULD) Expired keys are reclaimed actively: they leave memory (and `kv_keys`) within 2 s of expiry even if never accessed again, and the simultaneous expiry of 500 000 keys keeps concurrent GET p99 ≤ 200 ms.
- **SR-1** (MUST) Request bodies over 1 048 576 bytes are rejected with `413` without buffering them entirely, batch and `mget` size limits are enforced, and the server stays healthy afterwards.
- **SR-2** (MUST) Hostile input — deeply nested JSON, huge numbers, invalid UTF-8, lone surrogate escapes, keys with control characters or path tricks (`..`, `%2F`) — yields a 4xx, never a crash or a 5xx.
- **SR-3** (SHOULD) 500 idle or very slow client connections do not prevent other clients from being served (their p95 stays below 100 ms).
- **OR-1** (MUST) Configuration exactly through `PORT`, `DATA_DIR`, `MAX_KEYS` and `SNAPSHOT_INTERVAL_S` with the documented defaults; `DATA_DIR` is created if missing and nothing is written outside it.
- **OR-2** (SHOULD) Shutdown and restart times: with 1 000 000 keys, `SIGTERM` to exit takes ≤ 10 s and a restart reaches `/health` `200` in ≤ 15 s.
- **OR-3** (SHOULD) `GET /metrics` exposes the samples of *Metrics* in Prometheus text format with exact counts.
- **OR-4** (SHOULD) An unreadable or corrupt snapshot makes the server exit non-zero with a clear error message instead of silently starting empty.
- **OR-5** (MAY) `POST /v1/admin/snapshot` writes a snapshot on demand and answers `{"keys", "version"}`, and `SNAPSHOT_INTERVAL_S > 0` additionally snapshots periodically.

## Out of scope

Authentication, TLS, replication or clustering, durability of every write
(write-ahead logging), non-string values, transactions spanning several
requests, watches/subscriptions.
