# QA notes — kv-store (hidden from builders)

Always start the server with an explicit, fresh `DATA_DIR`. The example
session in SPEC.md was replayed against an independent model of the semantics
and is normative (including the metric values): run it verbatim on a fresh
store as a golden test. Preload large data sets through `POST /v1/batch`
(100 puts per batch), not with single PUTs.

## Edge cases worth probing

### Keys and values (FR-10, SR-2)
- Valid keys: `a`, a 256-character key, `.a`, `a.`, `...` (only `.` and `..`
  are excluded), `~`, `:`, `-_.~:` mixtures. Invalid → `400 invalid_key`: 257
  characters, `.`, `..`, `a b` (as `a%20b`), `é`, a key containing `!` or `*`.
  `a/b` → 400 or 404. Percent-encoded valid characters (`%41`) → decoded or
  rejected, both fine. In `mget`/`batch` bodies, keys like `"a\nb"`, `""`,
  `"../x"` → 400 `invalid_key`.
- Values: `""` is valid. A 65 536-byte ASCII value is accepted, 65 537 bytes →
  `413 value_too_large`. **Byte vs. character length:** 21 846 × `€` (3 bytes
  each = 65 538 bytes, only 21 846 characters) → 413; 16 384 × `😀` (4 bytes,
  2 UTF-16 units each = 65 536 bytes) → accepted. Round-trip `\u0000`, emoji,
  RTL text, `\"` and `\\` exactly. Lone surrogate `"\ud800"` → 400 or stored,
  never 5xx. Non-string values (`1`, `null`, `{}`, `[]`, `true`) and a missing
  `value` → `400 invalid_request`.

### TTL (FR-6, NFR-4)
- `ttl_ms` `0`, `-1`, `31536000001` → `400 invalid_ttl`; `"100"`, `1.5`, `true`
  → `400 invalid_request`; `1000.0` → accepted or 400; `null` → permanent.
- Precision: `ttl_ms: 300` → found at +150 ms, 404 at +450 ms (allow ±100 ms
  scheduling noise). `expires_at_ms` ≈ client clock + ttl (±1 s).
- An expired key: GET 404, absent from scan and `mget` (`found: false`),
  `DELETE` 404, `if_version: 0` succeeds with `created: true` and a version
  higher than the old one; it does not count against `MAX_KEYS`.
- A `PUT` without `ttl_ms` on a key that had a TTL makes it permanent
  (`expires_at_ms: null`, still there after the old deadline).
- Write 2 000 keys with `ttl_ms: 500`, never touch them, wait 3 s → `kv_keys`
  back to the baseline and `kv_expired_keys_total` +2 000 (lazy-only expiry
  fails NFR-4).

### Versions and CAS (FR-3, FR-4, FR-5)
- Fresh store: first write → version 1; every successful PUT/DELETE/batch +1;
  GET/scan/mget/400/404/409/415/507 do not change `kv_version`.
- A batch of 5 ops → all written keys share one version.
- `if_version` mismatch on an absent key → `current_version: null`. `if_version`
  `-1`, `"3"`, `2^53` → 400. `DELETE ?if_version=0`, `?if_version=abc` → 400.
- After SIGTERM + restart, the next write gets exactly `<old kv_version> + 1`.

### Scan (FR-7)
- Byte order across the whole alphabet: `-` < `.` < `0-9` < `:` < `A-Z` < `_`
  < `a-z` < `~`. A sort using locale, case-folding or UTF-16 collation is wrong.
- Prefix matching no key → `items: []`, `next_cursor: null`. Exactly-full final
  page → `next_cursor: null` already on that page. `limit` `0`, `1001`, `-5`,
  `abc` → 400; `limit=1000` OK; prefix of 257 characters or with `!` → 400.
- Cursor: a clearly invalid cursor such as `!!!` → 400. (If cursors are plain
  keys, a forged cursor that is a valid key may be accepted — tolerate.)
- Iterate 5 000 keys with `limit=7` while another client deletes and creates
  random *other* keys: the untouched keys appear exactly once, strictly ascending.

### mget and batch (FR-8, FR-9)
- `mget` with duplicates → one item per position; 0 or 1 001 keys → 400.
- Batch validation: empty `ops`, 101 ops, duplicate key, unknown `op`, a put
  without `value`, an invalid key at index 50 → 400 and **nothing** applied.
- Precondition failure in the *last* op → 409 with that `index`; the earlier
  ops' keys and `kv_version` are unchanged.
- No-op delete (`deleted: false`) still consumes a revision.
- Capacity with `MAX_KEYS=10`: 10 keys present; a batch deleting 1 and creating 1
  → 200 (net count stays 10); a batch creating 2 and deleting 1 → 507, nothing applied.

### Limits and protocol (FR-10, IR-2, SR-1)
- `MAX_KEYS=10`: 11th create → `507 store_full`; replacing an existing key →
  200; after a delete → create works again.
- `PUT` without `Content-Type` or with `text/plain` → 415;
  `application/json; charset=utf-8` → OK. GET/DELETE need no content type.
- 405: `POST /v1/kv/a`, `PATCH /v1/kv/a`, `GET /v1/batch`, `PUT /v1/kv`,
  `DELETE /metrics`. 404: `/v2/kv/a`, `/v1/kvx`, `/`.
- Body of 2 MB → `413 payload_too_large` (also with chunked encoding); the
  server may close the connection early — a client-side reset is acceptable if
  `/health` stays 200 and RSS does not jump by the body size.
- Hostile JSON: 100 000 nested `[` → 400; `{"value": "x", "ttl_ms": 1e999999}`,
  a 400-digit integer, invalid UTF-8 bytes, a JSON array as body → 400; never 5xx.

### Metrics (OR-3)
- All six `kv_requests_total` labels present (0) on a fresh server.
- After the example session: exact values as in SPEC.md.
- `kv_cas_failures_total` counts 409s from PUT, DELETE and batch.

### Snapshots (FR-11, OR-2, OR-4, OR-5)
- SIGTERM → exit code 0; restart → full scan identical (keys, values,
  versions, `expires_at_ms`); keys whose TTL ran out during downtime are gone.
- SIGTERM while 16 clients are writing: every write that got a 200 before the
  server stopped accepting must be in the snapshot.
- SIGKILL: losing writes since the last snapshot is allowed; whatever is
  loaded must be a complete earlier snapshot (never partial, never a crash
  loop). SIGKILL 50 ms after SIGTERM (mid-snapshot) with 1 M keys → the next
  start loads the old or the new snapshot completely.
- Corrupt snapshot: truncate every regular file under `DATA_DIR` to half its
  size (or overwrite with random bytes) → start must exit non-zero with a
  message (OR-4); starting silently empty is a robustness issue.
- Missing `DATA_DIR` (nested path) → created. Read-only `DATA_DIR` → clear
  error at start or at snapshot time, never a silent loss on SIGTERM without a
  message.
- `POST /v1/admin/snapshot` (MAY): `{"keys", "version"}` consistent with
  `kv_keys`/`kv_version`; then SIGKILL + restart → data as of that snapshot.

## Stress parameters
- **Lost updates / CAS** (NFR-1): 32 clients × 200 increments of one counter
  (GET → PUT with `if_version`, retry on 409). Final value `"6400"`, exactly
  6 400 successful CAS writes, `kv_cas_failures_total` = 409s seen by clients.
- **Unique versions** (NFR-1): fresh store, 64 clients × 1 000 blind PUTs on
  random keys from a set of 500. All returned versions must be distinct, and
  `kv_version` = 64 000 at the end.
- **Batch visibility** (NFR-1): a writer loops batches setting `x` and `y`
  to the same increasing counter; 8 readers each do `GET x` then `GET y`
  sequentially — `y` must never be older than the `x` just read. (FR-9,
  SHOULD: `mget [x, y]` must always return equal values.)
- **Bank transfer** (FR-9 + FR-8): 10 accounts holding `"1000"`; 16 clients
  move random amounts with `mget` + CAS batch; 8 auditors `mget` all 10 → the
  sum is always 10 000.
- **Monotonic reads**: one reader polling a key that 16 writers update →
  observed versions never decrease.
- **Throughput** (NFR-2): preload 100 000 keys with 100-byte values; 32 clients,
  80 % GET / 20 % PUT, random keys, 30 s → rps, p50/p95/p99, errors.
- **Scan cost** (NFR-2): preload 1 000 000 keys `k:%07d`; 200 sequential scans
  with random prefixes `k:00xx` and `limit=100` → p95; compare with the same
  scans at 10 000 keys (should be similar).
- **Memory** (NFR-3): RSS after the 1 M preload (keys 9 bytes, values 100 bytes).
- **Mass expiry** (NFR-4): 500 000 keys with `ttl_ms: 5000` written within ~1 s,
  8 clients GETting other keys throughout → p99 in the window around the expiry,
  `kv_keys` back to baseline within 2 s after the deadline (+0.5 s tolerance).
- **Shutdown/restart** (OR-2): with 1 M keys, time SIGTERM → exit and start → `/health` 200.
- **Slow clients** (SR-3): 500 sockets that send half a request line and then
  idle; another client's GETs must keep p95 < 100 ms. Also 500 idle keep-alive
  connections.

## Ambiguities QA must tolerate
- `/v1/kv/a/b` → 400 or 404; `/v1/kv/` (empty key) → 400, 404, 405 or treated as a scan.
- Percent-decoding of the key in the path; duplicate JSON fields; integral floats.
- Which error is reported when a request has several problems (except that
  `413 payload_too_large` wins).
- Cursor format and forged-but-plausible cursors; a cursor reused with another prefix.
- Extra metrics, `# HELP`/`# TYPE` lines, the `Content-Type` parameters of `/metrics`.
- Closing the connection after a 413.
- TTL timing within ±100 ms; `kv_keys` lag up to 2.5 s.
- After SIGKILL the revision counter restarts from the last snapshot, so
  versions handed out after it may be reused — by design (no write-ahead log),
  not a defect.
- OR-5 not implemented → 404/405 for `/v1/admin/snapshot`.

## Change request (extensibility probe)
Add **atomic increments**. New endpoint `POST /v1/kv/{key}/incr` with body
`{"delta": <integer>, "ttl_ms": <int|null>}` (`delta` required, |delta| ≤
2⁵³−1; wrong type → `400 invalid_request`). The stored value must be the
decimal text of a signed 64-bit integer (`^-?(0|[1-9][0-9]*)$`); an absent or
expired key counts as `"0"` and is created (subject to `MAX_KEYS` → 507). A
non-integer value → `409` with the new error code `not_an_integer`; a result
outside the signed 64-bit range → `409 overflow`; nothing changes on error.
The result is stored as a decimal string under a new revision, and the
response is `200 {"key", "value", "version", "created", "expires_at_ms"}`. An
existing key keeps its TTL unless `ttl_ms` is given; a created key gets
`ttl_ms` if given. Also add the batch operation `{"op": "incr", "key", "delta"}`
with the same rules (an error aborts the whole batch with `409` and its
`index`), count requests as `kv_requests_total{op="incr"}`, and update the
delivered tests, including a concurrency test (32 clients × 200 increments →
exactly `"6400"`). Expected effort for a competent developer familiar with the
code: about one hour.
