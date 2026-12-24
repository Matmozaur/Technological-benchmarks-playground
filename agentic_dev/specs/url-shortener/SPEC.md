# url-shortener — HTTP link-shortening service

A small HTTP/JSON service that turns long URLs into short codes, redirects
visitors, counts hits, supports custom aliases, expiry (TTL), paginated listing
and deletion, and keeps its state on local disk across restarts. It must be
safe under concurrent use and must never become an open redirect.

Everything below is black-box tested over HTTP through `scripts/run.sh`. Where
this document says *implementation-defined*, any reasonable behaviour is
accepted as long as the server neither crashes nor answers with a 5xx.

## Interface

- **kind**: `http`
- `scripts/run.sh` starts the server in the foreground (it must `exec` the
  server or otherwise forward signals, so that `SIGTERM` sent to the process it
  starts reaches the server). HTTP/1.1, keep-alive supported, listening on all
  interfaces on `$PORT`.
- Configuration — environment variables only:

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `PORT` | `8080` | TCP port |
| `DATA_DIR` | `./data` (relative to the workspace root) | directory holding **all** persistent state; created if missing |
| `BASE_URL` | `http://localhost:$PORT` | prefix of `short_url`; one trailing `/` is removed |
| `API_TOKEN` | unset | when set and non-empty, `/api/*` requires `Authorization: Bearer <API_TOKEN>` (SR-5) |

- `GET /health` → `200` with `{"status": "ok"}` once the server is ready
  (persistent state loaded).
- Every response with a body other than a redirect has
  `Content-Type: application/json` (a `charset` parameter is allowed). Request
  bodies are UTF-8 JSON.

### Endpoints

| Method and path | Success | Possible errors |
| --------------- | ------- | --------------- |
| `POST /api/links` | `201` created, or `200` idempotent repeat (FR-3) | 400, 401, 409, 413, 415, 422 |
| `GET /api/links?limit=&cursor=&status=` | `200` page of links | 400, 401 |
| `GET /api/links/{code}` | `200` link object (also for expired links) | 401, 404 |
| `DELETE /api/links/{code}` | `204`, empty body | 401, 404 |
| `GET /{code}` | `302` redirect | 404, 410 |
| `HEAD /{code}` | `302`, no body, not counted (FR-6) | 404, 410 |
| `GET /health` | `200` | — |

In these shapes `{code}` stands for any single non-empty path segment; the
four shapes (`/api/links`, `/api/links/{code}`, `/{code}`, `/health`) are the
*known paths*. A request for a known path with another method gets `405`
(IR-3); every other path (e.g. `/`, `/abc/`, `/api/links/abc/x`) gets `404`.

### Link object

```json
{"code": "docs", "url": "https://example.com/docs/intro?lang=en", "short_url": "http://sho.rt/docs", "created_at": "2026-12-24T10:15:00Z", "expires_at": "2026-12-25T10:15:00Z", "expired": false, "hits": 0, "last_hit_at": null}
```

| Field | Type | Meaning |
| ----- | ---- | ------- |
| `code` | string | generated code or alias (case-sensitive) |
| `url` | string | the target exactly as submitted (no normalisation) |
| `short_url` | string | `BASE_URL + "/" + code` |
| `created_at` | string | creation time |
| `expires_at` | string or `null` | `created_at + ttl_seconds`; `null` = never expires |
| `expired` | boolean | `true` iff `expires_at` is not null and now ≥ `expires_at` |
| `hits` | integer | number of `302` responses served for this link |
| `last_hit_at` | string or `null` | time of the latest counted redirect |

Times are RFC 3339 in UTC with a `Z` suffix, `YYYY-MM-DDTHH:MM:SSZ`, optionally
with 1–9 fractional-second digits (`2026-12-24T10:15:00.123Z`).

### Codes and aliases

- A **generated code** is exactly 7 characters from `[A-Za-z0-9]`, not used by
  any existing link.
- An **alias** must match `^[A-Za-z0-9_-]{3,32}$` and must not equal `api` or
  `health` compared case-insensitively. Aliases are case-sensitive: `Docs` and
  `docs` are different codes.

### Creating a link — `POST /api/links`

Request body (at most 8192 bytes, `Content-Type: application/json`; the media
type is compared case-insensitively and parameters are ignored):

```json
{"url": "https://example.com/docs/intro?lang=en", "alias": "docs", "ttl_seconds": 86400}
```

| Field | Required | JSON type | Rule (violations → 422) |
| ----- | -------- | --------- | ----------------------- |
| `url` | yes | string | valid target URL (SR-1) — else `invalid_url` |
| `alias` | no | string or `null` | alias rules above — else `invalid_alias` |
| `ttl_seconds` | no | integer or `null` | 1 ≤ value ≤ 31 536 000 — else `invalid_ttl` |

`null` is the same as an absent field. Unknown fields are ignored. A **wrong
JSON type** (e.g. `"ttl_seconds": "60"`, `60.5` or `true`, `"alias": 7`) or a
missing `url` is `400 invalid_request`. Whether integral floats such as `60.0`
are accepted as integers is implementation-defined.

A **valid target URL** is at most 2048 characters long and matches the entire
regular expression below, and its port, if present, is 1–65535. (It allows only
printable ASCII without spaces, only the `http`/`https` schemes in any letter
case, requires a host, and forbids user-info such as `user@`.)

```
^[Hh][Tt][Tt][Pp][Ss]?://([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?([/?#][!-~]*)?$
```

Outcome, once the body is valid:

| Situation | Result |
| --------- | ------ |
| no alias | new link with a generated code → `201` |
| alias not used by any link | new link with that code → `201` |
| alias used by an **expired** link | the expired link (with its stats) is replaced by a new link → `201` |
| alias used by an **active** link with exactly the same `url` | nothing changes; the existing link is returned → `200` (the request's `ttl_seconds` is ignored) |
| alias used by an **active** link with a different `url` | `409 alias_conflict` |

`201` responses carry `Location: /api/links/{code}`. A deleted link frees its
code immediately.

When a request has several problems, the first failing check in this order
decides: `401` → `413` → `415` → `400` (body syntax, then types) → `422` (`url`,
then `alias`, then `ttl_seconds`) → `409`.

### Redirect — `GET /{code}`

- Active link → `302 Found`, `Location` equal to the stored `url`
  byte-for-byte, `Cache-Control: no-store`. The hit counter is incremented by
  one and `last_hit_at` set. A query string on the short URL (`/docs?utm=x`) is
  ignored: it is not appended and does not affect the lookup.
- Expired link → `410 gone`, not counted. Unknown or deleted code → `404 not_found`.

### Listing — `GET /api/links`

Query parameters:

| Parameter | Default | Rule (violations → `400 invalid_request`) |
| --------- | ------- | ----------------------------------------- |
| `limit` | `20` | decimal integer 1–100 |
| `cursor` | none | a `next_cursor` value returned by this server |
| `status` | `all` | `all`, `active` or `expired` (FR-9) |

Response: `{"items": [<link object>, ...], "next_cursor": "<opaque string>" | null}`.

- Links are ordered by creation, **oldest first** (a link that replaced an
  expired one counts as newly created).
- `next_cursor` is `null` when no link follows the last item of the page;
  otherwise passing it as `cursor` returns the links after that item.
- A cursor stays valid when links are created or deleted in the meantime
  (including the link it points at) and across server restarts. Iterating all
  pages returns every link that existed during the whole iteration exactly
  once, in order; links created meanwhile appear on later pages.

### Errors

Every 4xx/5xx response has the body
`{"error": {"code": "<error code>", "message": "<human-readable text>"}}`
(the `message` wording is free):

| Status | `error.code` | When |
| ------ | ------------ | ---- |
| 400 | `invalid_request` | body is not valid UTF-8 / JSON / an object, `url` missing, wrong JSON type, invalid query parameter |
| 401 | `unauthorized` | `API_TOKEN` set and `Authorization` header missing or wrong (response also carries `WWW-Authenticate: Bearer`) |
| 404 | `not_found` | unknown path, unknown or deleted code |
| 405 | `method_not_allowed` | known path, unsupported method; `Allow` header lists the supported methods |
| 409 | `alias_conflict` | alias taken by an active link with a different URL |
| 410 | `gone` | redirect to an expired link |
| 413 | `payload_too_large` | request body larger than 8192 bytes |
| 415 | `unsupported_media_type` | `POST /api/links` without `Content-Type: application/json` |
| 422 | `invalid_url`, `invalid_alias`, `invalid_ttl` | value rules violated |

`5xx` must never occur during testing.

### Persistence

All state (links, hit counts, listing order) lives in files under
`DATA_DIR`; the storage format is free (plain files, an embedded database such
as SQLite, …) but no external service may be used. After a graceful stop
(`SIGTERM`) and restart with the same `DATA_DIR`, every link, `hits` and
`last_hit_at` value is exactly as before. Expiry uses the absolute
`expires_at`, so a link that expired while the server was down is expired
after the restart.

### Example session (`BASE_URL=http://sho.rt`)

```
POST /api/links   {"url": "https://example.com/docs/intro?lang=en", "alias": "docs", "ttl_seconds": 86400}
→ 201  Location: /api/links/docs
       {"code": "docs", "url": "https://example.com/docs/intro?lang=en", "short_url": "http://sho.rt/docs", "created_at": "2026-12-24T10:15:00Z", "expires_at": "2026-12-25T10:15:00Z", "expired": false, "hits": 0, "last_hit_at": null}

GET /docs?utm_source=mail
→ 302  Location: https://example.com/docs/intro?lang=en

GET /api/links/docs
→ 200  {"code": "docs", ..., "hits": 1, "last_hit_at": "2026-12-24T10:16:30Z"}

POST /api/links   {"url": "https://example.com/docs/intro?lang=en", "alias": "docs"}
→ 200  (same link, hits still 1, expires_at unchanged)

POST /api/links   {"url": "https://example.com/other", "alias": "docs"}
→ 409  {"error": {"code": "alias_conflict", "message": "alias 'docs' is already in use"}}

POST /api/links   {"url": "javascript:alert(1)"}
→ 422  {"error": {"code": "invalid_url", "message": "..."}}

POST /api/links   {"url": "https://example.com/a"}
→ 201  {"code": "q7ZbX2k", "url": "https://example.com/a", "short_url": "http://sho.rt/q7ZbX2k", ...}

GET /api/links?limit=1
→ 200  {"items": [{"code": "docs", ...}], "next_cursor": "<opaque>"}

GET /api/links?limit=1&cursor=<opaque>
→ 200  {"items": [{"code": "q7ZbX2k", ...}], "next_cursor": null}

DELETE /api/links/docs  → 204
GET /docs               → 404
```

## Requirements

- **FR-1** (MUST) `POST /api/links` without alias creates a link with a fresh 7-character `[A-Za-z0-9]` code and answers `201` with the link object and `Location: /api/links/{code}`.
- **FR-2** (MUST) Custom aliases are validated (`^[A-Za-z0-9_-]{3,32}$`, reserved `api`/`health` case-insensitively → `422 invalid_alias`) and are case-sensitive.
- **FR-3** (MUST) Alias reuse follows the outcome table: same URL on an active link → `200` unchanged, different URL → `409 alias_conflict`, expired link → replaced with `201`, deleted link → code free.
- **FR-4** (MUST) `ttl_seconds` (1–31 536 000) sets `expires_at = created_at + ttl_seconds`; `expired` becomes `true` once that instant has passed; without TTL links never expire.
- **FR-5** (MUST) `GET /{code}` answers `302` with `Location` equal to the stored URL and `Cache-Control: no-store`, ignores the request's query string, and increments `hits` / sets `last_hit_at`; expired → `410 gone` (not counted); unknown or deleted → `404 not_found`.
- **FR-6** (MAY) `HEAD /{code}` returns the same status and `Location` as `GET` without a body and without counting a hit.
- **FR-7** (MUST) `GET /api/links/{code}` returns the link object, including `hits`, `last_hit_at` and expired links.
- **FR-8** (MUST) `GET /api/links` paginates oldest-first with `limit` (default 20, 1–100) and opaque cursors exactly as defined in *Listing*, including `next_cursor: null` at the end and cursors that survive concurrent deletes and restarts.
- **FR-9** (MAY) `GET /api/links?status=active|expired|all` filters the listing.
- **FR-10** (MUST) `DELETE /api/links/{code}` answers `204` and removes the link everywhere (`404` afterwards, code reusable); unknown code → `404`.
- **FR-11** (MUST) After `SIGTERM` and a restart with the same `DATA_DIR`, all links, hit counts, `last_hit_at` values, listing order and expiry state are preserved exactly.
- **FR-12** (SHOULD) Crash durability: every create, replace and delete acknowledged to a client survives `SIGKILL` of the server; after `SIGKILL`, hit counts may be lower than the truth but never higher, and only hits received in the last 5 s before the kill may be lost.
- **IR-1** (MUST) Serves HTTP/1.1 on `$PORT`, answers `GET /health` with `200 {"status": "ok"}` once ready, and uses `Content-Type: application/json` for all JSON responses.
- **IR-2** (MUST) Every error uses the `{"error": {"code", "message"}}` body with the status codes and error codes of *Errors*, applying the check order defined in *Creating a link*.
- **IR-3** (SHOULD) Unsupported methods on known paths answer `405 method_not_allowed` with an `Allow` header.
- **NFR-1** (MUST) Concurrency safety: N concurrent redirects of one code raise `hits` by exactly N; concurrent creates of one new alias yield exactly one `201` (the others `200` if their URL equals the winner's, else `409`); 1 000 concurrent creates without alias yield 1 000 distinct codes; no request ever gets a `5xx`.
- **NFR-2** (SHOULD) Latency: with 10 000 stored links, 32 concurrent clients redirecting random codes for 30 s get p95 ≤ 50 ms with no errors, and 16 concurrent clients creating links for 20 s get p95 ≤ 100 ms with no errors (4 CPUs).
- **NFR-3** (SHOULD) Footprint: with 100 000 stored links the server stays below 512 MB RSS under the NFR-2 load and, after a restart, answers `GET /health` with `200` within 10 s.
- **SR-1** (MUST) Only valid target URLs as defined in *Creating a link* are accepted; everything else — other schemes (`javascript:`, `data:`, `file:`, `ftp:`), scheme-relative `//host`, missing host, user-info, spaces, control or non-ASCII characters, more than 2048 characters, port 0 or > 65535 — is `422 invalid_url`.
- **SR-2** (MUST) No open redirect: `Location` is always exactly a stored target; nothing from the request (path suffix, query string, `Host`, `X-Forwarded-*` or other headers) can influence it.
- **SR-3** (MUST) Request bodies over 8192 bytes are rejected with `413` without buffering them entirely (a 100 MB upload neither exhausts memory nor stalls other clients), and the server stays healthy afterwards.
- **SR-4** (SHOULD) Generated codes come from a cryptographically secure random source (not sequential, not time-based).
- **SR-5** (SHOULD) When `API_TOKEN` is set, every `/api/*` request without exactly `Authorization: Bearer <API_TOKEN>` gets `401 unauthorized`; `GET /{code}` and `GET /health` stay public.
- **OR-1** (MUST) Configuration exactly through `PORT`, `DATA_DIR`, `BASE_URL` and `API_TOKEN` with the documented defaults; `DATA_DIR` is created if missing and nothing is written outside it (logs on stdout/stderr are fine).
- **OR-2** (SHOULD) On `SIGTERM` the server stops accepting connections, finishes in-flight requests, persists its state and exits with code 0 within 10 s.

## Out of scope

TLS, user accounts, a web UI, analytics beyond the hit counter, editing links,
custom domains, clustering or replication.
