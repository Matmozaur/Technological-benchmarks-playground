# QA notes — url-shortener (hidden from builders)

Always start the server with an explicit, fresh `DATA_DIR` (a temp dir) and an
explicit `BASE_URL` (e.g. `http://sho.rt`), so `short_url` is predictable.
Compare timestamps against the local clock with ±2 s tolerance.

## Edge cases worth probing

### URL validation (SR-1) — expected results of the spec regex
Accept (201): `https://example.com`, `http://example.com/`,
`HTTPS://Example.COM/A?b=c#d` (stored and redirected **as given**, not
lower-cased), `https://example.com:8443/x`, `http://[2001:db8::1]:8080/`,
`http://10.0.0.1`, `https://example.com/@user` (`@` in the path is fine),
`https://example.com?q=1`, `https://example.com#top`, `http://host:65535`,
`https://example.com/%0d%0aSet-Cookie:x` (percent-encoded — harmless, stored
verbatim), a URL of exactly 2048 characters.

Reject (422 `invalid_url`): `ftp://example.com`, `javascript:alert(1)`,
`data:text/html,hi`, `file:///etc/passwd`, `//example.com`, `https://`,
`https:///path`, `https://user:pw@example.com`, `https://google.com@evil.com`,
`http://host:`, `http://host:0`, `http://host:65536`, `https://exa mple.com`,
`https://example.com/a b`, `https://exämple.com` (non-ASCII), `http:/example.com`,
`httpx://example.com`, `https://example.com\t`, `"https://example.com\r\nX: y"`
(JSON-escaped CR/LF), `https://example.com:80:80`, `https://ex_ample.com`,
`" https://example.com"` (leading space), 2049 characters, empty string.

### Body and type handling (IR-2)
- `[]`, `"str"`, `null`, `42` as body → 400. `{}` (no url) → 400. Invalid UTF-8
  bytes → 400. Trailing garbage after the object (`{"url": "…"} x`) → 400.
  10 000 nested `[` → 400 (must not crash or 500). Duplicate keys:
  implementation-defined.
- `url` as number / array / object / `null` → 400 (url is required, so `null` = missing).
- `alias`: `"ab"` (2 chars), 33 chars, `"a.b"`, `"a b"`, `"ünï"`, `""` → 422;
  `"API"`, `"Health"` → 422 (reserved, case-insensitive); `"apix"`, `"_-_"` → 201;
  `7`, `true`, `["x"]` → 400; `null` → like absent.
- `ttl_seconds`: `0`, `-1`, `31536001` → 422; `31536000` and `1` → 201;
  `"60"`, `60.5`, `true`, `[60]` → 400; `null` → never expires; `60.0` / `6e1`
  → 201 (as 60) or 400, both acceptable; `1e400` → 400 or 422, never 500.
  Note that `true` is a classic bug where booleans pass as integers.
- `Content-Type`: `application/json; charset=utf-8` and `Application/JSON` →
  accepted; missing, `text/plain`, `application/x-www-form-urlencoded`,
  `application/json-patch+json` → 415.
- Check order: a 9 KB body with `Content-Type: text/plain` → 413; an invalid
  JSON body with `text/plain` → 415; `{"url": "ftp://x", "alias": "a"}` → 422
  `invalid_url` (url before alias); `{"url": 5, "alias": "a"}` → 400.
- Unknown fields (`{"url": "…", "foo": 1}`) are ignored → 201.

### Alias semantics (FR-2, FR-3)
- `Docs` and `docs` are distinct links.
- Same alias + same URL again → 200, body identical except possibly `hits`,
  `created_at`/`expires_at` unchanged even if a different `ttl_seconds` was sent.
- Same alias + different URL → 409; URL comparison is exact (`https://a.com`
  vs `https://a.com/` are different → 409).
- Alias of an expired link (create with `ttl_seconds: 1`, wait ≥ 1.5 s) → new
  POST with any URL → 201, `hits` 0, new `created_at`, listing places it last.
- Alias of a deleted link → 201.
- A generated code must never collide with an existing alias (create aliases
  of 7 alphanumeric characters, then many generated links).

### Redirect (FR-5, FR-6, SR-2)
- `Location` byte-for-byte equal to the stored URL, including fragment and
  original letter case. `Cache-Control: no-store` present.
- `/docs?utm=x` → stored target unchanged (query not appended). `/docs/` and
  `/docs/x` → 404. `Host: evil.com` and `X-Forwarded-Host: evil.com` must not
  change anything (also not `short_url` — that comes from `BASE_URL` only).
- Expired → 410 with JSON error body, `hits` unchanged. Unknown → 404.
- Percent-encoded codes (`/%64ocs`) and `//docs`: implementation-defined
  (404 or redirect), never 5xx.
- `HEAD` (MAY): if implemented, no body and no hit; if not, 405 is acceptable.

### Listing (FR-8, FR-9)
- 45 links, `limit=20` → pages of 20, 20, 5; last `next_cursor` is `null`.
  40 links, `limit=20` → the second page must already have `next_cursor: null`.
- Delete the link a cursor points at, then follow the cursor → continues with
  the next link, no duplicates, no gaps. Create links between pages → they
  appear at the end. Restart the server between pages → the cursor still works.
- `limit=0`, `101`, `-1`, `abc`, `1.5`, empty → 400; `cursor=garbage` → 400;
  `status=foo` → 400 (or ignored if FR-9 is not implemented).
- Expired links appear in the default listing with `"expired": true`.

### Persistence and lifecycle (FR-11, FR-12, OR-1, OR-2)
- SIGTERM: exits 0 within 10 s; restart → identical `GET /api/links` output
  (all pages), identical `hits` / `last_hit_at`.
- SIGKILL right after a create/delete was acknowledged → restart → the
  create/delete is there. 100 redirects, wait 6 s, SIGKILL, restart → `hits` = 100.
  Immediately after a burst, SIGKILL → `hits` ≤ true count (never more).
- Expiry across downtime: `ttl_seconds: 2`, SIGTERM, wait 3 s, start → 410.
- Missing `DATA_DIR` is created (also nested, e.g. `$TMP/a/b/c`). Two servers
  with different `DATA_DIR`s on different ports are fully isolated. Check that
  nothing is written to the workspace or `/tmp` outside `DATA_DIR` (best effort:
  compare directory listings before/after).
- A read-only or corrupt `DATA_DIR`: implementation-defined, but a clear error
  and non-zero exit is better than starting silently empty (note it in robustness).

### Auth (SR-5) — start with `API_TOKEN=s3cret`
- No header, `Bearer wrong`, `Basic …`, `Bearer s3cret ` (trailing space) → 401
  with `WWW-Authenticate`. `bearer s3cret` (lower-case scheme): accept or 401
  both fine. Correct token → normal behaviour. `/health` and `/{code}` work
  without a token. 401 takes precedence over 404/400/413.

### Methods (IR-3)
`PUT /api/links`, `PATCH /api/links/docs`, `POST /docs`, `DELETE /health` →
405 with `Allow`. `GET /`, `GET /api`, `GET /api/links/docs/x` → 404.

## Stress parameters
- **Redirect load** (NFR-2): 10 000 links, 32 concurrent workers, 30 s, random
  codes → rps, p50/p95/p99, errors. Afterwards the sum of `hits` must equal the
  number of `302` responses (count them client-side).
- **Create load** (NFR-2): 16 workers, 20 s, no alias → p95, errors, and all
  returned codes distinct.
- **Hit-count race** (NFR-1): 64 workers × 500 `GET /{code}` on one code →
  `hits` = 32 000 exactly.
- **Alias race** (NFR-1): 50 concurrent creates of one new alias, 25 with URL
  A and 25 with URL B → exactly one 201; the rest 200 (same URL as winner) or
  409 (other URL). Repeat 20 times with new aliases.
- **Mixed race**: concurrent create/delete/redirect of the same alias for 10 s
  → no 5xx, final state consistent between `GET /api/links/{code}` and redirect.
- **Footprint** (NFR-3): bulk-create 100 000 links (16 workers), measure RSS
  under the redirect load, then SIGTERM, restart and time until `/health` is 200.
- **Big body** (SR-3): POST 100 MB with `Content-Length` set; the server may
  answer 413 early and close the connection — a client-side `BrokenPipe` /
  `ConnectionReset` while sending is acceptable as long as `/health` stays 200,
  other clients are served meanwhile, and RSS does not grow by more than ~50 MB.
  Also try a chunked body without `Content-Length`.
- **Slow clients** (report only): 200 idle open connections; other clients must
  still be served.

## Ambiguities QA must tolerate
- Fractional seconds in timestamps (any 1–9 digits) or none.
- `Location` on `201` may be absolute (`BASE_URL/api/links/{code}`) instead of
  relative; on `200` it may be absent.
- `302` response body (empty or a short text/HTML/JSON) and its content type.
- Closing the connection after 413.
- Integral floats for `ttl_seconds`, duplicate JSON keys, percent-encoded or
  double-slash paths.
- Whether expired links are physically purged later — as long as the API
  behaves as specified (410 on redirect, visible in `GET /api/links/{code}`
  and listing until replaced or deleted).
- Order in which `Allow` lists methods.

## Change request (extensibility probe)
Add per-link **hit limits**. `POST /api/links` accepts an optional `max_hits`
field (integer 1–1 000 000 000 or `null`; wrong JSON type → `400
invalid_request`; out of range → `422` with the new error code
`invalid_max_hits`, checked after `ttl_seconds`). Every link object gains two
fields: `max_hits` (integer or `null`) and `remaining_hits` (`max_hits − hits`,
or `null` when unlimited). Once `hits` reaches `max_hits` the link is
*exhausted*: `GET /{code}` answers `410 gone` without counting, the link is
reported with `"expired": true`, the listing filter `status=expired` includes
it, and its alias can be reused exactly like an expired link. Under concurrent
redirects the number of `302` responses for a link must never exceed
`max_hits`. The limit and the counters persist across restarts. Update the
delivered tests (validation, exhaustion, alias reuse, a concurrency test).
Expected effort for a competent developer familiar with the code: about one hour.
