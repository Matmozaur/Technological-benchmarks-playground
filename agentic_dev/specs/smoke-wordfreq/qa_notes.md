# QA notes (hidden from builders)

## Edge cases worth probing
- Empty input, input with no words (only punctuation/whitespace), a single huge word (50 MB without separators).
- Mixed case (`The`, `THE`, `the`) must collapse into `the`; digits-only words (`2024`) are words.
- Ties: equal counts must be ordered by word ascending (byte order: digits before letters).
- Non-ASCII letters (`é`, `ß`, CJK) and invalid UTF-8 bytes are separators — `café` yields `caf`.
- CRLF line endings, NUL bytes, no trailing newline.
- `--top 0`, `--top -1`, `--top abc`, `--top` without value, `--top=3`, repeated options (last one wins is acceptable, an error is acceptable — but it must not crash), `--format xml`, two FILE arguments, FILE that is a directory, missing FILE, `-` for stdin.
- On every error: exit code as specified, nothing on stdout, one line on stderr.

## Stress parameters
- 200 MB of generated text with ~50k unique words: wall time and peak RSS.
- 1 GB of a single repeated word (memory must stay flat).
- 2M unique words (memory proportional to unique words is fine).

## Change request (extensibility probe)
Add an `--exclude FILE` option: `FILE` contains stop words, one per line
(case-insensitive, blank lines ignored). Excluded words are not counted at all
(they do not contribute to `total_words` or `unique_words`). A missing or
unreadable exclude file is exit code 1. Update the delivered tests accordingly.
