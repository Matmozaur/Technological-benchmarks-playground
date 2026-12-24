# wordfreq (buggy fixture)

Deliberately buggy copy of the reference implementation of `specs/smoke-wordfreq` used by the harness tests.
Pure Python 3 (stdlib), no dependencies.

* Build: `bash scripts/build.sh` (syntax check only)
* Test: `bash scripts/test.sh`
* Run: `bash scripts/run.sh [--top N] [--min-length L] [--format text|json] [FILE]`

Design: hand-written argument parser (so every usage error is one stderr line
and exit code 2), input streamed in 1 MiB chunks with the trailing partial word
carried over to the next chunk, counts kept in a `Counter` keyed by the
lower-cased word bytes.
