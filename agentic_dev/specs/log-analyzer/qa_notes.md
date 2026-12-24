# QA notes — log-analyzer (hidden from builders)

The worked examples in SPEC.md (and `assets/sample.summary.{txt,json}`) were
computed with two independent reference scripts and are normative: use them
as golden tests. A good order-independence check is to shuffle
`spec_assets/sample.log`, split it into three files, gzip one of them, and
compare every subcommand's output with the unsplit file.

## Edge cases worth probing

### Line grammar and validity (FR-2, FR-3, FR-4)
- Calendar validity: `29/Feb/2024` and `29/Feb/2000` are well-formed; `29/Feb/2026`
  and `29/Feb/2100` are malformed; `31/Apr/…`, second `60`, hour `24`, minute `60`
  are malformed. Offset `+2359` is well-formed, `+2400` and `+0060` malformed.
- Status `099`, `000`, `600`, `999` → malformed (regex matches, range check fails).
  `BYTES` with 13 digits or `DURATION_MS` with 10 digits → malformed. Leading
  zeros (`007`) are fine and mean 7.
- Separators: a tab instead of a space, two spaces, a trailing space, a missing
  field, `HTTP/2` (needs `d.d`), lowercase method → malformed. `PURGE`,
  `HTTP/2.0` and `HTTP/9.9` are well-formed.
- Quoted fields: `"a\"b"` and `"a\\"` are well-formed; `"a\"` followed by end of
  line is malformed. A NUL byte, a TAB or a `\r` *inside* the quoted user agent is
  still well-formed (valid UTF-8, matches `[^"\\]`); only one trailing `\r` is
  stripped, so `…12\r\r` is malformed.
- UTF-8: multi-byte characters in the user agent are fine. Invalid sequences
  (lone continuation byte `\x80`, overlong `\xC0\xAF`, UTF-16 surrogate
  `\xED\xA0\x80`, truncated sequence at end of line) make the line malformed — a
  decoder that silently substitutes U+FFFD is a bug.
- Length: build a well-formed line of exactly 65 536 bytes (pad the user agent)
  → well-formed; 65 537 bytes → malformed. A long but valid user agent (~65 000
  bytes) must not crash a backtracking regex engine (stack overflow on the
  `(?:[^"\\]|\\.)*` group is a real failure mode) — the line is well-formed.
- **Lines after an over-long line must still be processed.** Put a 200 KB line in
  the middle of the sample and check that `lines` = 201 non-empty lines and the
  other counts are unchanged except `malformed` + 1. Silent truncation of the
  rest of the file is a critical bug.
- `TARGET` starting with `?` (e.g. `"GET ?x=1 HTTP/1.1"`) gives an **empty path
  key** — `top --by path` must print `<count><TAB>` (JSON `"key": ""`). `TARGET`
  `*` gives the key `*`. Paths containing `"` or `\` (allowed by `[!-~]`) must be
  escaped correctly in JSON output.
- IP is not validated: `....`, `::`, `ABCDEF` are well-formed; `2001:DB8::1` and
  `2001:db8::1` are different keys.
- Empty lines are not counted (`lines` excludes them); a whitespace-only line is
  malformed. A file containing only `\n\n\n`, an empty file, an empty gzip member
  and `/dev/null` all give `lines: 0`, `first: -`.
- Offset conversion across midnight / month / year: `31/Dec/2026:23:30:00 -0100`
  → `2027-01-01T00:30:00Z` (also check it lands in the right timeline day bucket).

### Reports (FR-5 … FR-8, IR-3)
- Percentiles with n = 1, 2, 3, 100, 101 against the nearest-rank formula; an
  implementation using interpolation or `floor` gives different values for small n.
- Ties in `top` across all four `--by` keys; byte-order (not numeric, not
  locale) sorting: `198.51.100.8` < `198.51.100.99`, uppercase before lowercase,
  `/Z` < `/a`.
- `top --limit` larger than the number of distinct keys; `distinct` must count
  before truncation.
- `timeline --bucket minute` with a gap spanning midnight; `--bucket day` with
  offsets that move requests into the previous/next UTC day; a single request
  (one bucket); filters that leave the first/last bucket empty must shrink the
  range (range is computed over *filtered* requests).
- JSON with zero requests: `first`/`last`/`duration_ms` are `null`, `status` has
  five zero entries, `items`/`buckets` are empty lists. Exactly one object and a
  trailing newline; no extra text on stdout.

### Filters (FR-9 … FR-12)
- Boundaries: a request at exactly `--since` is kept; at exactly `--until` it is
  dropped. `--until 2026-03-14T10:00:00+01:00` equals `09:00:00Z`. Date-only form.
- Invalid timestamps → exit 2: `2026-02-30`, `2026-03-14T24:00:00Z`,
  `2026-03-14 09:00:00`, fractional seconds `…:00.000Z`, lowercase `z`, `+0100`
  without colon, empty string.
- `--status`: `4XX` accepted; `600`, `6xx`, `20`, `2xxx`, `abc`, empty value,
  `2xx,,404` (empty token) → exit 2.
- `--method get` matches `GET`; `--method GET1`, `--method ''` → exit 2.
- Option not applicable: `summary --limit 3`, `timeline --by ip`, `top --bucket hour` → exit 2.
- `--format xml`, `--by user`, `--bucket week`, `--limit 0`, `--limit -1`,
  `--limit abc`, `--limit 1.5` → exit 2.

### Inputs and errors (FR-1, FR-13, IR-1, IR-2)
- Missing file listed *after* a valid one → exit 1, `error: …` on stderr, empty
  stdout (no partial report). Same for a directory and for a file with mode 000
  (the QA user is not root).
- `--` followed by a file literally named `-x.log`; `-` mixed with files.
- Two files where the first has no trailing newline: its last line must not be
  joined with the first line of the next file.
- Gzip: plain text in a file named `x.gz` must be read as plain; gzip data in a
  file named `x.log` must be decompressed; gzip on stdin; `cat a.gz b.gz` (two
  members) must yield both parts; a gzip file truncated in the middle → exit 1
  with nothing on stdout; random bytes after a valid gzip magic → exit 1.
- No subcommand, unknown subcommand, options before the subcommand → exit 2.

## Stress parameters
- **Main workload** (NFR-1/NFR-2): generate ~1 GB (≈ 5 M lines) over 7 days
  with 50 000 distinct IPs, 10 000 distinct path keys (half with query strings),
  durations uniform in 0–9 999 ms, ~0.5 % malformed lines, mixed offsets, mildly
  out of order. Measure wall time and peak RSS for `summary`, `top --by ip`,
  `timeline --bucket minute`. Generate with a fixed seed and keep the generator
  in `harness/perf/` so every technology gets identical bytes.
- **Doubling check** (NFR-1): the same generator for ~2 GB with identical key
  sets; peak RSS must not rise by more than max(25 %, 32 MB). Storing every
  duration (instead of a per-value histogram) fails this.
- **Gzip**: the 1 GB file gzip-compressed, `summary` — same memory bound.
- **Single huge line** (SR-1): `head -c 1G /dev/zero | tr '\0' 'a' | gzip > bomb.gz`
  (~1 MB compressed). Expected: `lines: 1`, `malformed: 1`, exit 0, peak RSS
  < 512 MB. Then the same with a valid line before and after it (`lines: 3`,
  `requests: 2`).
- **Cardinality worst case** (report only, no threshold): 1 M distinct path keys;
  `timeline --bucket minute` over one year of sparse data (~525 600 buckets, must
  finish in reasonable time — not quadratic).
- **Startup** (NFR-4): median of 5 runs of `summary` on empty stdin.
- **Garbage** (SR-2): 100 MB from `/dev/urandom` → exit 0, every non-empty line
  malformed, no crash.

## Ambiguities QA must tolerate
- Repeating an option: last-wins or exit 2 are both fine (a crash is not).
- Wording after `error: ` and the usage text are free. Extra stderr lines in
  addition to the single `warning: …` line are at most a minor issue.
- `--help` (OR-1, MAY): if not implemented, exit 2 is acceptable.
- A `--limit` beyond 64-bit range: accepting it (as "all") or exit 2 are both fine.
- `-` given twice: the second read may see EOF.
- Writing to a closed pipe (`… | head -1`): any exit code is fine as long as the
  process terminates promptly.
- Timestamps that convert to before 1970 or after 9999 UTC: implementation-defined.
- Option values that start with `-` in the separate-argument form
  (`--path-prefix -x`): either form of handling is fine; `--path-prefix=-x` must work.

## Change request (extensibility probe)
Add a second input format. New option `--input-format F` for all subcommands:
`clf` (the current format, default) or `jsonl`; any other value is exit 2. In
`jsonl` mode every non-empty line must be a JSON object with these fields
(other fields are ignored):

| Field | Type | Rule |
| ----- | ---- | ---- |
| `ts` | string | `YYYY-MM-DDTHH:MM:SSZ` or `YYYY-MM-DDTHH:MM:SS±HH:MM`, real calendar instant |
| `ip` | string | non-empty |
| `method` | string | uppercase letters only |
| `target` | string | non-empty printable ASCII without spaces; the path-key rule applies |
| `status` | integer | 100–599 |
| `bytes` | integer | ≥ 0 |
| `duration_ms` | integer | ≥ 0 |

A line that is not valid JSON, not an object, misses a field or violates a rule
is malformed (counted and skipped as today). Gzip detection, filters, all three
reports and both output formats work unchanged. Update the delivered tests
(at least: one well-formed jsonl line per report, three malformed variants, and
the unknown-format usage error). Expected effort for a competent developer
familiar with the code: under one hour if parsing is separated from aggregation.
