# wordfreq — word frequency counter (smoke spec)

A deliberately small command-line tool. This spec exists to validate the
benchmark pipeline end-to-end quickly and cheaply; use the larger specs for
meaningful comparisons.

## Interface

- **kind**: `cli`
- Invocation (through the delivery contract): `scripts/run.sh [OPTIONS] [FILE]`
- Options:
  - `--top N` — print only the first `N` entries (`N` ≥ 1; default: all)
  - `--min-length L` — ignore words shorter than `L` characters (`L` ≥ 1; default 1)
  - `--format text|json` — output format (default `text`)
- Reads `FILE`, or standard input when `FILE` is omitted or is `-`.
- Options and `FILE` may appear in any order; both `--top 5` and `--top=5` forms must be accepted.

### Words

A **word** is a maximal run of ASCII letters and digits (`[A-Za-z0-9]+`). Every
other byte/character is a separator. Words are compared case-insensitively and
printed lowercased.

### Output

`text` format — one line per word, `<count><TAB><word>`, sorted by count
descending, then by word ascending (byte order). Empty input prints nothing.

```
$ printf 'the cat and The dog\nthe end\n' | scripts/run.sh --top 2
3	the
1	and
```

`json` format — exactly one JSON object followed by a newline:

```json
{"total_words": 7, "unique_words": 5, "top": [{"word": "the", "count": 3}, {"word": "and", "count": 1}]}
```

`total_words` and `unique_words` are counted after `--min-length` filtering
and before `--top` truncation; `top` has the same order and truncation as the
text format. Whitespace inside the JSON is not significant.

### Exit codes

| Code | Meaning |
| ---- | ------- |
| 0 | success |
| 1 | `FILE` cannot be read (does not exist, is a directory, permission denied) |
| 2 | invalid usage: unknown option, missing/non-integer/out-of-range value, unknown format, more than one `FILE` |

On a non-zero exit code, a one-line human-readable message goes to stderr and
nothing is written to stdout.

## Requirements

- **FR-1** (MUST) Reads text from `FILE`, or from stdin when `FILE` is omitted or is `-`.
- **FR-2** (MUST) Splits words exactly as defined in *Words* and counts them case-insensitively.
- **FR-3** (MUST) `text` output format and ordering exactly as defined in *Output*.
- **FR-4** (MUST) `--top N` limits the output to the first `N` entries.
- **FR-5** (SHOULD) `--min-length L` ignores words shorter than `L` characters.
- **FR-6** (SHOULD) `--format json` prints the JSON object defined in *Output*.
- **IR-1** (MUST) Exit codes and error behaviour exactly as defined in *Exit codes*.
- **NFR-1** (SHOULD) Streams its input: a 200 MB input completes in under 20 s and peak memory grows with the number of unique words, not with the input size.
- **NFR-2** (MAY) Input that is not valid UTF-8 never causes a crash (bytes outside `[A-Za-z0-9]` are separators).
