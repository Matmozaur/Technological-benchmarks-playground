# <name> — <one-line purpose>

<!--
TEMPLATE. Copy this directory to specs/<kebab-name>/, replace every <...>,
delete every HTML comment, then validate (specs/README.md §9).
This file is shown verbatim to the builders: no hints about QA-only
material or tests they will not see, no technology names.
Careful: the parser does not understand HTML comments, so never put a
requirement-shaped line (dash, bold ID) or a kind line inside a comment.
-->

<2–5 sentences of context: what the program does, for whom, and at what scale.
Say what it must be good at (e.g. "a single streaming pass over multi-gigabyte
input", "correct under heavy concurrency").>

Everything below is black-box tested through `scripts/run.sh`. Where this
document says *implementation-defined*, any reasonable behaviour is accepted as
long as the program does not crash.

## Interface

<!--
Keep the kind line exactly as below (cli or http); it is parsed.
For an http service, replace the cli bullets with:
  * scripts/run.sh starts the server in the foreground on $PORT (default 8080)
    and must exec it so SIGTERM reaches the server; what SIGTERM does.
  * an environment-variable table: PORT, DATA_DIR (all persistent state; created
    if missing), any limits.
  * GET /health -> 200 once ready (state loaded).
  * an endpoint table (method, path, success status, possible errors), then per
    endpoint: request JSON (types, required/optional, null, unknown fields),
    response JSON, limits; the error body shape with machine-readable codes;
    404 for unknown paths, 405 for wrong methods; persistence and concurrency
    semantics; pagination guarantees.
-->

- **kind**: `cli`
- Invocation (through the delivery contract): `scripts/run.sh [OPTIONS] [FILE...]`
- `FILE` is a path or `-` for standard input; with no `FILE`, standard input is read.
- Options may appear before or after `FILE`s; both `--opt VALUE` and
  `--opt=VALUE` are accepted; `--` ends option parsing. Repeating an option is
  implementation-defined.

### Options

| Option | Value | Default |
| ------ | ----- | ------- |
| `--format F` | `text` or `json` | `text` |
| `--limit N` | integer `N` ≥ 1 | all |

### Input

<!-- Encoding (UTF-8? bytes?), line endings (CRLF?), final line without
terminator, empty input, what makes a record malformed and what happens to it
(skipped and counted? fatal?), size expectations. Give a portable regex or
grammar for every record format and say that the entire line must match. -->

<Exact input format.>

### Output

<!-- Byte-exact formats per mode: separators, trailing newline, number
formatting, ordering AND tie-breaks, empty-input behaviour. JSON: the exact
shape, whether whitespace/key order matter, null handling. -->

`text` format — one line per entry, `<count><TAB><key>`, sorted by count
descending, then by key ascending (byte order). Empty input prints nothing.

`json` format — exactly one JSON object followed by a newline:

```json
{"total": 3, "items": [{"key": "a", "count": 2}, {"key": "b", "count": 1}]}
```

### Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | success |
| 1 | an input cannot be read (missing, a directory, permission denied) |
| 2 | invalid usage: unknown option, missing or invalid value |

On a non-zero exit code, one line starting with `error: ` goes to stderr and
nothing is written to stdout.

### Worked example

<!-- Normative. Produce it with a script (ideally two independent ones) and
paste the output verbatim. Larger samples go to assets/ (builders see them as
spec_assets/), together with their expected outputs. -->

```
$ printf 'a\nb\na\n' | scripts/run.sh --format json
{"total": 3, "items": [{"key": "a", "count": 2}, {"key": "b", "count": 1}]}
```

## Requirements

<!--
One line per requirement, outside code fences:
dash, space, bold ID, space, priority in parentheses, text.
Prefixes: FR functional, IR interface, NFR non-functional, SR security,
OR operability. Priorities MUST / SHOULD / MAY (scoring weights 3 / 2 / 1);
aim for 50-70 % MUST. Number each prefix from 1. Standard specs: 15-25 lines.
Every line must name an observable effect; point to the sections above for
the details. NFRs: quantified workload + threshold, feasible on 4 CPUs / 8 GB,
generous enough for any mainstream technology.
-->

- **FR-1** (MUST) Reads `FILE`s, or standard input when no `FILE` is given or a `FILE` is `-`.
- **FR-2** (MUST) Produces the `text` output exactly as defined in *Output*, including ordering and tie-breaks.
- **FR-3** (SHOULD) `--format json` prints the JSON object defined in *Output*.
- **FR-4** (MAY) `--limit N` prints only the first `N` entries.
- **IR-1** (MUST) Exit codes and error behaviour exactly as defined in *Exit codes*.
- **NFR-1** (SHOULD) Streams its input: a 1 GB input completes in under 60 s and peak RSS stays below 256 MB (4 CPUs).
- **SR-1** (MUST) Arbitrary bytes (invalid UTF-8, NUL bytes, a single 100 MB line) never cause a crash or a hang.
- **OR-1** (MAY) `--help` prints usage to stdout and exits 0.

## Out of scope

<What builders must not spend time on: other formats, GUIs, configuration
files, network access, ...>
