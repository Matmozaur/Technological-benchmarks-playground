# log-analyzer — access-log summary tool

A command-line tool that reads web-server access logs (from files or stdin),
skips and counts malformed lines, and prints either a summary or a top-N
ranking, as text or JSON. It must work in one streaming pass with memory that
depends on the number of *distinct* values, not on the number of lines.

Everything below is black-box tested through `scripts/run.sh`.

## Interface

- **kind**: `cli`
- `scripts/run.sh summary [--format F] [FILE...]`
- `scripts/run.sh top [--by K] [--limit N] [--format F] [FILE...]`
- The subcommand (`summary` or `top`) must be the first argument. Options and
  `FILE`s may follow in any order. Every option accepts both `--opt VALUE` and
  `--opt=VALUE`.
- `FILE` is a path, or `-` for standard input. With no `FILE`, standard input is
  read. Several `FILE`s are processed in the given order as one combined input.

| Option | Applies to | Value | Default |
| ------ | ---------- | ----- | ------- |
| `--format F` | both | `text` or `json` | `text` |
| `--by K` | `top` | `ip`, `path` or `status` | `path` |
| `--limit N` | `top` | integer `N` ≥ 1 | `10` |

### Log format

Input is a sequence of lines terminated by `\n` (the last line needs no
terminator). One trailing `\r` is removed from every line. Empty lines are
ignored: they are neither requests nor malformed.

A line is a **request** if the entire line matches

```
TIMESTAMP IP METHOD PATH STATUS BYTES DURATION_MS
```

with exactly one space between fields, where:

| Field | Rule |
| ----- | ---- |
| `TIMESTAMP` | `YYYY-MM-DDTHH:MM:SSZ`, a real UTC instant: year 1970–9999, the day exists in that month (Gregorian leap years), hour 00–23, minute and second 00–59 |
| `IP` | one or more of `0-9 a-f A-F : .`, compared as an exact string |
| `METHOD` | one or more uppercase ASCII letters `A-Z` |
| `PATH` | `/` followed by zero or more printable ASCII characters other than space (`!` to `~`), compared as an exact string |
| `STATUS` | three digits, 100–599; its **class** is `Nxx` where `N` is the first digit |
| `BYTES` | 1–12 digits |
| `DURATION_MS` | 1–9 digits |

Example: `2026-03-14T09:00:00Z 10.0.0.1 GET /index.html 200 512 12`

Every other non-empty line (wrong field count, extra spaces, bad values,
non-ASCII bytes, …) is **malformed**: it is skipped and counted, never fatal.

### `summary`

Text — exactly these 12 lines, in this order:

```
requests: <number of requests>
malformed: <number of malformed lines>
unique_ips: <distinct IP values among requests>
total_bytes: <sum of BYTES>
status_1xx: <requests with status class 1xx>
status_2xx: ...
status_3xx: ...
status_4xx: ...
status_5xx: ...
p50_ms: <nearest-rank 50th percentile of DURATION_MS>
p90_ms: <90th>
p99_ms: <99th>
```

**Nearest-rank percentile**: sort the `n` durations ascending as `v[1..n]`;
`pK = v[r]` with `r = ceil(K·n / 100)`. Example: durations `5 1 9 3` → sorted
`1 3 5 9` → p50 = 3, p90 = 9, p99 = 9. When there are no requests, the three
percentiles are printed as `-`.

JSON — one object, the same values (percentiles `null` when there are no requests):

```json
{"requests": 4, "malformed": 1, "unique_ips": 2, "total_bytes": 2048,
 "status": {"1xx": 0, "2xx": 3, "3xx": 0, "4xx": 1, "5xx": 0},
 "p50_ms": 3, "p90_ms": 9, "p99_ms": 9}
```

### `top`

Counts requests per key (`--by ip`: the IP, `--by path`: the PATH,
`--by status`: the three-digit STATUS) and prints the `--limit` most frequent
keys, sorted by count descending, then by key ascending (byte order).

Text — one line per key: `<count><TAB><key>`. No requests: no output.

JSON — one array: `[{"key": "/index.html", "count": 3}, ...]`; `key` is always
a string (also for status). No requests: `[]`.

### Exit codes and errors

| Code | Meaning |
| ---- | ------- |
| 0 | success |
| 1 | a `FILE` cannot be read (missing, a directory, permission denied) |
| 2 | invalid usage: missing or unknown subcommand, unknown option, missing or invalid option value, an option given to a subcommand it does not apply to |

On a non-zero exit code, a one-line message goes to stderr and nothing is
written to stdout. Whitespace inside JSON output is not significant; every
output ends with a newline (except the empty text output of `top`).

## Requirements

- **FR-1** (MUST) Reads the given `FILE`s in order as one input, or stdin when there is no `FILE` or a `FILE` is `-`.
- **FR-2** (MUST) Recognises requests exactly as defined in *Log format*; skips and counts every malformed line.
- **FR-3** (MUST) `summary` prints the text report exactly as defined, including nearest-rank percentiles.
- **FR-4** (MUST) `top` counts by `--by`, orders and truncates with `--limit` exactly as defined.
- **FR-5** (SHOULD) `--format json` prints the JSON documents defined for both subcommands.
- **IR-1** (MUST) Command-line syntax, exit codes and error behaviour exactly as defined.
- **NFR-1** (SHOULD) Streams its input: 1 million lines (about 60 MB) are processed in under 10 s, and memory grows with the number of distinct IPs, paths and durations, not with the number of lines.
