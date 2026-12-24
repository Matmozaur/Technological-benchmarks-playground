# log-analyzer — streaming access-log analyzer

A command-line tool that reads web-server access logs (plain or gzip-compressed,
from files or stdin), skips and counts malformed lines, and prints aggregate
reports: a summary, top-N rankings and a time-bucketed timeline, as text or
JSON. It must work in a single streaming pass with memory bounded by the number
of *distinct* keys, so it can process multi-gigabyte logs.

Everything below is black-box tested through `scripts/run.sh`. Where this
document says *implementation-defined*, any reasonable behaviour is accepted as
long as the program does not crash.

## Interface

- **kind**: `cli`
- Invocation (through the delivery contract): `scripts/run.sh SUBCOMMAND [OPTIONS] [FILE...]`
- `SUBCOMMAND` is one of `summary`, `top`, `timeline` and must be the first argument.
- `OPTIONS` and `FILE` arguments may follow in any order. Every option accepts
  both `--opt VALUE` and `--opt=VALUE`. A lone `--` ends option parsing; every
  later argument is a `FILE` (even if it starts with `-`).
- `FILE` is a path, or `-` for standard input. With no `FILE`, standard input is
  read. Several `FILE`s are processed in the given order as one combined input.
  The program never writes to, creates or deletes any file.

### Options

| Option | Applies to | Value | Default |
| ------ | ---------- | ----- | ------- |
| `--format F` | all | `text` or `json` | `text` |
| `--since T` | all | timestamp (see *Time filters*); keep requests with time ≥ `T` | no lower bound |
| `--until T` | all | timestamp; keep requests with time < `T` | no upper bound |
| `--status LIST` | all | comma-separated tokens; each is a code `100`–`599` or a class `1xx`–`5xx` (`x` case-insensitive) | all statuses |
| `--method LIST` | all | comma-separated methods, letters only, matched case-insensitively | all methods |
| `--path-prefix P` | all | keep requests whose *path key* starts with `P` (byte comparison) | no restriction |
| `--by K` | `top` only | `ip`, `path`, `status` or `method` | `path` |
| `--limit N` | `top` only | integer `N` ≥ 1 | `10` |
| `--bucket B` | `timeline` only | `minute`, `hour` or `day` | `hour` |
| `--help` | any position, also alone | prints usage to stdout, exit 0 (see OR-1) | — |

Filters combine with AND; the tokens inside one `LIST` combine with OR. An
option given for a subcommand it does not apply to (e.g. `summary --limit 3`)
is a usage error. Repeating an option is implementation-defined (last one wins,
or a usage error).

### Time filters

`--since` / `--until` accept exactly these forms:

- `YYYY-MM-DDTHH:MM:SSZ` — UTC, e.g. `2026-03-14T09:00:00Z`
- `YYYY-MM-DDTHH:MM:SS+HH:MM` / `-HH:MM` — with offset, e.g. `2026-03-14T10:00:00+01:00` (= `09:00:00Z`)
- `YYYY-MM-DD` — midnight UTC of that day

Years are 1970–9999 and dates and times must exist (same rules as for log
timestamps). Anything else (including impossible dates such as `2026-02-30`)
is a usage error. `--since` ≥ `--until` is not an error: nothing matches.

### Log line format

The input is a sequence of lines terminated by `\n`. One trailing `\r` is
removed from every line before parsing (CRLF files). The last line does not need
a terminator. Lines never span two input files. **Empty lines** (zero bytes after
removing the terminator) are ignored entirely: they are neither counted as lines
nor as malformed. Every other line is either *well-formed* or *malformed*.

A line is **well-formed** if and only if all of the following hold:

1. It is valid UTF-8 and at most 65 536 bytes long (terminator excluded).
2. The **entire** line matches this regular expression (portable syntax: no
   look-arounds or back-references; `[!-~]` is printable ASCII without space):

   ```
   ^([0-9A-Fa-f:.]+) - ([!-~]+) \[([0-9]{2})/([A-Z][a-z]{2})/([0-9]{4}):([0-9]{2}):([0-9]{2}):([0-9]{2}) ([+-])([0-9]{2})([0-9]{2})\] "([A-Z]+) ([!-~]+) (HTTP/[0-9]\.[0-9])" ([0-9]{3}) ([0-9]{1,12}|-) "((?:[^"\\]|\\.)*)" "((?:[^"\\]|\\.)*)" ([0-9]{1,9})$
   ```

   Fields separated by exactly one space:
   `IP - USER [DD/Mon/YYYY:HH:MM:SS ±HHMM] "METHOD TARGET PROTOCOL" STATUS BYTES "REFERER" "USER_AGENT" DURATION_MS`
3. The timestamp is a real calendar instant: `Mon` is one of `Jan Feb Mar Apr
   May Jun Jul Aug Sep Oct Nov Dec` (case-sensitive), the year is 1970–9999,
   the day exists in that month (Gregorian leap years), hour 00–23, minute
   00–59, second 00–59; the offset hours are 00–23 and offset minutes 00–59.
4. `STATUS` is 100–599.

Field semantics:

| Field | Meaning |
| ----- | ------- |
| `IP` | client address, compared as an exact string (no IPv4/IPv6 validation or normalisation) |
| `USER`, `PROTOCOL`, `REFERER`, `USER_AGENT` | must match the grammar; otherwise ignored (escape sequences are not interpreted) |
| `METHOD` | uppercase request method, any letters (`PURGE` is valid) |
| `TARGET` | request target; its **path key** is `TARGET` up to (not including) the first `?` or `#` — no decoding, case-sensitive |
| `STATUS` | HTTP status code; its **class** is `Nxx` where `N` is the first digit |
| `BYTES` | response size; `-` means 0 |
| `DURATION_MS` | request duration in whole milliseconds |

Timestamps are converted to UTC using the offset: `13/Mar/2026:23:01:14 -0900`
is `2026-03-14T08:01:14Z`. All timestamps printed by the tool are UTC in the
form `YYYY-MM-DDTHH:MM:SSZ`. Instants that fall before
`1970-01-01T00:00:00Z` or after `9999-12-31T23:59:59Z` after conversion are
implementation-defined.

A well-formed line is a **request**. A request that fails any filter is
*filtered out*; all reports are computed over the requests that pass every
filter. Malformed lines are skipped and counted; they are never fatal.

### Subcommand `summary`

Text format — exactly these 18 lines, in this order, `key: value`:

```
lines: <non-empty lines read>
malformed: <malformed lines>
requests: <requests passing all filters>
filtered_out: <well-formed lines removed by filters>
unique_ips: <distinct IP among requests>
unique_paths: <distinct path keys among requests>
total_bytes: <sum of BYTES over requests>
first: <earliest request timestamp, UTC>
last: <latest request timestamp, UTC>
status_1xx: <requests with status class 1xx>
status_2xx: ...
status_3xx: ...
status_4xx: ...
status_5xx: ...
duration_p50_ms: <nearest-rank 50th percentile of DURATION_MS over requests>
duration_p90_ms: <90th>
duration_p99_ms: <99th>
duration_max_ms: <maximum>
```

Invariant: `lines = malformed + requests + filtered_out`. When `requests` is 0,
`first`, `last` and the four `duration_*` values are printed as `-`.

**Nearest-rank percentile**: sort the `n` durations ascending as `v[1..n]`;
`pK = v[r]` with `r = ceil(K·n / 100)` (integer arithmetic: `r = (K·n + 99) div 100`).
Example: durations `5 1 9 3` → sorted `1 3 5 9` → p50 = 3 (r = 2), p90 = 9
(r = 4), p99 = 9 (r = 4), max = 9.

JSON format (`--format json`) — one object:

```json
{"lines": 200, "malformed": 8, "requests": 192, "filtered_out": 0, "unique_ips": 18, "unique_paths": 12, "total_bytes": 5293515, "first": "2026-03-14T08:01:14Z", "last": "2026-03-14T11:58:05Z", "status": {"1xx": 2, "2xx": 130, "3xx": 14, "4xx": 30, "5xx": 16}, "duration_ms": {"p50": 171, "p90": 389, "p99": 2495, "max": 2739}}
```

When `requests` is 0, `first`, `last` and `duration_ms` are `null`; `status`
still has all five keys (with 0).

### Subcommand `top`

Counts requests per key (`--by ip|path|status|method`; the status key is the
3-digit code as a string) and prints the `--limit` most frequent keys, ordered
by count descending, then by key ascending in **byte order** (so
`198.51.100.8` sorts before `198.51.100.99`).

Text format — one line per key, `<count><TAB><key>`; no requests prints nothing.

JSON format:

```json
{"by": "status", "requests": 192, "distinct": 13, "items": [{"key": "200", "count": 120}, {"key": "404", "count": 16}]}
```

`requests` = requests passing the filters, `distinct` = number of distinct keys
among them (before `--limit`), `items` = the same rows and order as the text format.

### Subcommand `timeline`

Counts requests per UTC time bucket (`--bucket minute|hour|day`). A bucket starts
at a UTC instant aligned to its size (`HH:MM:00`, `HH:00:00`, `00:00:00`). The
output covers **every** bucket from the one holding the earliest request to the
one holding the latest request, inclusive, **including empty buckets** (all
counts 0), in ascending time order. `--since`/`--until` filter requests but do
not extend this range. No requests prints nothing (text) / an empty `buckets`
list (JSON).

Text format — one line per bucket, `<start><TAB><requests><TAB><status_4xx><TAB><status_5xx>`.

JSON format:

```json
{"bucket": "hour", "buckets": [{"start": "2026-03-14T08:00:00Z", "requests": 67, "status_4xx": 10, "status_5xx": 5}]}
```

### Output and errors

- Text output: lines terminated by `\n`, nothing else on stdout.
- JSON output: exactly one JSON object followed by `\n`. Whitespace and key
  order inside the JSON are not significant; counts are JSON integers.
- When at least one malformed line was skipped, a successful run writes the
  line `warning: <N> malformed line(s) skipped` to stderr exactly once. Nothing
  else is required on stderr.

| Exit code | Meaning |
| --------- | ------- |
| 0 | success (also when malformed lines were skipped) |
| 1 | an input cannot be read: file missing, a directory, permission denied, corrupt or truncated gzip data |
| 2 | invalid usage: no/unknown subcommand, unknown option, missing or invalid option value, option not applicable to the subcommand |

On exit code 1 or 2, a single line starting with `error: ` goes to stderr and
**nothing** is written to stdout (no partial report), even if other inputs were
already processed.

### Worked example — `assets/sample.log`

`assets/sample.log` (copied into your workspace as `spec_assets/sample.log`)
has 201 lines: 1 empty line, 8 malformed lines and 192 requests, with mixed
time-zone offsets, query strings, `-` byte counts, an escaped quote inside a
user agent, IPv6 clients and an hour (10:00 UTC) without traffic. The expected
outputs below are normative; `assets/sample.summary.txt` and
`assets/sample.summary.json` contain the two `summary` outputs verbatim.

```
$ scripts/run.sh summary spec_assets/sample.log
lines: 200
malformed: 8
requests: 192
filtered_out: 0
unique_ips: 18
unique_paths: 12
total_bytes: 5293515
first: 2026-03-14T08:01:14Z
last: 2026-03-14T11:58:05Z
status_1xx: 2
status_2xx: 130
status_3xx: 14
status_4xx: 30
status_5xx: 16
duration_p50_ms: 171
duration_p90_ms: 389
duration_p99_ms: 2495
duration_max_ms: 2739
```

(stderr: `warning: 8 malformed line(s) skipped`; exit code 0.)

```
$ scripts/run.sh top --by path --limit 5 spec_assets/sample.log
34	/api/v1/items
25	/
25	/static/app.js
20	/api/v1/items/42
19	/api/v1/login

$ scripts/run.sh top spec_assets/sample.log --by=ip --limit 3
16	203.0.113.150
15	198.51.100.8
15	198.51.100.99

$ scripts/run.sh top --by method spec_assets/sample.log
136	GET
37	POST
10	PUT
7	HEAD
2	DELETE

$ scripts/run.sh timeline spec_assets/sample.log
2026-03-14T08:00:00Z	67	10	5
2026-03-14T09:00:00Z	83	14	7
2026-03-14T10:00:00Z	0	0	0
2026-03-14T11:00:00Z	42	6	4

$ scripts/run.sh summary --status 5xx,404 --since 2026-03-14T09:00:00Z spec_assets/sample.log
lines: 200
malformed: 8
requests: 21
filtered_out: 171
unique_ips: 14
unique_paths: 6
total_bytes: 510761
first: 2026-03-14T09:04:47Z
last: 2026-03-14T11:54:30Z
status_1xx: 0
status_2xx: 0
status_3xx: 0
status_4xx: 10
status_5xx: 11
duration_p50_ms: 420
duration_p90_ms: 1841
duration_p99_ms: 2739
duration_max_ms: 2739

$ scripts/run.sh top --by status --format json spec_assets/sample.log
{"by": "status", "requests": 192, "distinct": 13, "items": [{"key": "200", "count": 120}, {"key": "404", "count": 16}, {"key": "500", "count": 11}, {"key": "201", "count": 8}, {"key": "301", "count": 7}, {"key": "304", "count": 7}, {"key": "401", "count": 7}, {"key": "400", "count": 4}, {"key": "403", "count": 3}, {"key": "503", "count": 3}]}
```

## Requirements

- **FR-1** (MUST) Reads one or more `FILE`s in order as one combined input, or stdin when no `FILE` is given or a `FILE` is `-`; a file given twice is processed twice.
- **FR-2** (MUST) Classifies every non-empty line as well-formed or malformed exactly as defined in *Log line format* (grammar, calendar validity, status range, UTF-8 validity, 65 536-byte limit); malformed lines are counted and skipped, never fatal.
- **FR-3** (MUST) Line handling: `\n` terminators, one trailing `\r` removed, a final line without terminator is processed, empty lines are ignored and not counted.
- **FR-4** (MUST) Converts every timestamp to UTC using its offset, and prints all timestamps as `YYYY-MM-DDTHH:MM:SSZ`.
- **FR-5** (MUST) `summary` computes every field defined in *Subcommand `summary`* and prints the text format exactly (18 lines, fixed order, `-` when there are no requests).
- **FR-6** (MUST) Duration percentiles use the nearest-rank definition exactly (p50, p90, p99) plus the maximum, as integers.
- **FR-7** (MUST) `top` supports `--by ip|path|status|method` and `--limit N`, uses the path key (query string and fragment removed) for `path`, and orders by count descending then key ascending in byte order.
- **FR-8** (MUST) `timeline` supports `--bucket minute|hour|day` with UTC-aligned buckets and includes every empty bucket between the first and the last non-empty bucket.
- **FR-9** (MUST) `--since` (inclusive) and `--until` (exclusive) accept exactly the three timestamp forms of *Time filters* and compare against the UTC request time.
- **FR-10** (MUST) `--status` accepts comma-separated codes and classes (`2xx,404`) and keeps requests matching any token.
- **FR-11** (SHOULD) `--method` accepts comma-separated methods matched case-insensitively and keeps requests matching any of them.
- **FR-12** (MAY) `--path-prefix P` keeps only requests whose path key starts with `P`.
- **FR-13** (SHOULD) Gzip input is detected by its magic bytes (`1f 8b`), not by file name, and decompressed transparently for files and stdin, including multi-member (concatenated) gzip streams; corrupt or truncated gzip data is exit code 1.
- **FR-14** (SHOULD) A successful run that skipped malformed lines writes exactly one line `warning: <N> malformed line(s) skipped` to stderr.
- **IR-1** (MUST) Command-line syntax exactly as in *Interface*: subcommand first, options and files in any order, `--opt VALUE` and `--opt=VALUE`, `--` ends options, options not applicable to the subcommand rejected.
- **IR-2** (MUST) Exit codes 0/1/2 as defined; on exit 1 or 2 exactly one line starting with `error: ` on stderr and nothing on stdout.
- **IR-3** (MUST) `--format json` prints exactly one JSON object followed by a newline with the shapes defined for `summary`, `top` and `timeline` (`null` values when there are no requests).
- **NFR-1** (MUST) Streaming with bounded memory: memory may grow with the number of distinct IPs, path keys, duration values and timeline buckets but not with the number of lines; `summary` over a 1 GB log (about 5 million lines, ≤ 50 000 distinct IPs, ≤ 10 000 distinct path keys, durations < 10 000 ms) peaks below 512 MB RSS, and doubling the input with the same key sets raises peak RSS by less than 25 % (or 32 MB, whichever is larger).
- **NFR-2** (SHOULD) Throughput: each subcommand processes that 1 GB uncompressed log in under 120 s (4 CPUs).
- **NFR-3** (MUST) Deterministic output: the result depends only on the multiset of input lines, not on their order, on how they are split across files, or on the run; ties are broken exactly as specified.
- **NFR-4** (MAY) Startup: processing an empty input finishes in under 1 s.
- **SR-1** (SHOULD) A line of any length (including a single multi-gigabyte line without terminator, e.g. a decompressed gzip bomb) is treated as malformed without exceeding the NFR-1 memory bound.
- **SR-2** (MUST) Arbitrary bytes (invalid UTF-8, NUL bytes, binary garbage, extremely long fields, huge numbers) never cause a crash, hang, stack trace or non-zero exit; such lines are malformed.
- **OR-1** (MAY) `--help` prints a usage text listing subcommands and options to stdout and exits 0.

## Out of scope

Other log formats, configuration files, colours, interactive or "follow" modes,
locale-dependent number formatting, parallel output files.
