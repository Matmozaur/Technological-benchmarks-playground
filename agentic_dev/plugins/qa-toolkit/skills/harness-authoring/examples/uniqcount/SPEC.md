# uniqcount — count distinct lines (example spec for the harness-authoring skill)

## Interface

- **kind**: `cli`
- Invocation: `scripts/run.sh [--ignore-case] [--min-count N] [--format text|json] [FILE]`
- Reads `FILE`, or standard input when `FILE` is omitted or is `-`. Options and `FILE` may
  appear in any order; `--min-count 3` and `--min-count=3` are equivalent.
- A **line** is a maximal sequence of bytes not containing `\n`. A final line without a trailing
  `\n` is a line; an empty input has no lines. Empty lines are lines. Lines are compared byte-wise.
- `--ignore-case`: lines are compared ASCII-case-insensitively and printed lower-cased.
- `--min-count N`: print only lines occurring at least `N` times (`N` ≥ 1, default 1).
- `text` output (default): one line per distinct line, `<count><TAB><line>\n`, sorted by count
  descending, then by line ascending (byte order).
- `json` output: one object followed by a newline,
  `{"total_lines": T, "distinct_lines": D, "lines": [{"line": "...", "count": n}, ...]}`;
  `T` and `D` are counted before `--min-count` filtering, `lines` has the text-format order.
- Exit codes: `0` success; `1` `FILE` cannot be read; `2` invalid usage (unknown option,
  missing / non-integer / out-of-range value, unknown format, more than one `FILE`). On a non-zero
  exit a one-line message goes to stderr and nothing to stdout.

## Requirements

- **FR-1** (MUST) Reads `FILE`, or stdin when `FILE` is omitted or is `-`.
- **FR-2** (MUST) Counts identical lines; `text` output format and ordering exactly as defined.
- **FR-3** (SHOULD) `--ignore-case` as defined.
- **FR-4** (SHOULD) `--min-count N` as defined.
- **FR-5** (MAY) `--format json` as defined.
- **IR-1** (MUST) Exit codes and error behaviour as defined.
- **NFR-1** (SHOULD) 100 MB of input with 10 000 distinct lines completes in under 10 s, and memory grows with the number of distinct lines, not with the input size.
