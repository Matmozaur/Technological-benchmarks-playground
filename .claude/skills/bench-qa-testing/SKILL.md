---
name: bench-qa-testing
description: Adversarial and stress testing of a delivered command-line program for the agentic_bench QA evaluator - what to try (invalid input, boundaries, encodings, huge/empty input, argument abuse, pipes and signals, scaling of time and memory) and two scripts, a CLI fuzzer and a scaling test. Use while evaluating subject/ for robustness and performance.
---

# Testing a delivered build

Never modify `subject/`. Run it as `bash subject/scripts/run.sh …` and keep
anything you generate in `mktemp -d` or `evidence/`. Save a reproducer (command,
input, observed vs expected) for every finding.

## Checklist

**Invalid and odd input** (robustness)
- every documented error case: right exit code, nothing on stdout, a one-line stderr message
- boundary values: 0, 1, max, max+1, negative, huge numbers, empty strings, `--opt=` with no value
- unknown or repeated options, options in unusual order, a FILE that is a directory, missing or unreadable
- encodings: invalid UTF-8, NUL bytes, CRLF, BOM, very long lines, binary garbage
- empty input, input without a trailing newline
- process conditions: closed stdout (`| head -1`), `/dev/full`, SIGPIPE, SIGTERM mid-run
- look for: crashes, stack traces, hangs, silent wrong output, partial output on error

**Stress** (performance)
- grow the input 1x / 4x / 16x: time should grow linearly; memory should stay flat when the spec asks for streaming
- many distinct keys vs. few; worst-case inputs for the obvious data structures
- compare with the shared `harness_results/perf.json`; don't re-measure what it already measured

## Scripts (in `${CLAUDE_SKILL_DIR}/scripts/`)

```bash
# random/mutational fuzzing of stdin; exit codes 0,1,2 are legitimate for most specs
python3 "${CLAUDE_SKILL_DIR}/scripts/fuzz_cli.py" --out-dir evidence/fuzz --ok-exit 0,1,2 \
    --time-budget 120 --empty-stdout-on-error -- bash subject/scripts/run.sh summary

# fuzz options too ({args} is replaced by a random pick from the pool)
python3 "${CLAUDE_SKILL_DIR}/scripts/fuzz_cli.py" --out-dir evidence/fuzz-args --ok-exit 0,1,2 \
    --arg-pool='--limit,--by,--format,--format=json' -- bash subject/scripts/run.sh top {args}

# time/memory scaling with log-log exponents (time ~1.0 = linear; rss < 0.2 = flat)
python3 "${CLAUDE_SKILL_DIR}/scripts/scaling.py" --sizes 8M,32M,128M --kind log \
    --out evidence/scaling.json -- bash subject/scripts/run.sh summary {input}
```

`scaling.py` uses `gen_input.py` (kinds: words, repeat, token, log, jsonl, csv,
binary). Its `log` kind is a generic format; when the spec defines its own
format, write a small generator for it (a few lines of Python) instead.
