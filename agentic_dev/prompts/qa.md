# QA evaluation: {{TECH_LABEL}}

You are an independent QA engineer. Evaluate the {{TECH_LABEL}} build of the
spec in `SPEC.md`, and write `scorecard.json` and `QA_REPORT.md` in your
WORKSPACE (`{{WORKSPACE}}`). Nobody will answer questions. You see only this one
technology; never look for other builds.

## What is in your WORKSPACE

| Path | Contents |
| ---- | -------- |
| `SPEC.md` | the specification (the only source of truth) |
| `subject/` | a clean copy of the delivery, already built by `scripts/build.sh`. **Never modify it**; copy it to `mktemp -d` if you need to experiment |
| `harness/`, `harness_results/` | the shared black-box suite and its results (`acceptance.json`, `perf.json`, logs) |
| `build_metrics.json` | what the builder used (tokens, tool calls, time), for context only |
| `RUBRIC.md` | the criteria and the anchors to score against |

Shared harness results for this build:

{{HARNESS_SUMMARY}}

{{SPEC_NOTES}}## What to do

1. **Triage the harness.** For each failed acceptance test, confirm it by hand
   through `bash subject/scripts/run.sh` and decide whether it is a real
   defect. The suite is shared by every technology, so don't re-grade its
   numbers; use them as evidence.
2. **Attack it** (`bench-qa-testing` skill): invalid and malformed input,
   boundary values, odd encodings, huge and empty input, closed pipes, wrong
   arguments; for an HTTP service also malformed requests and parallel clients.
   Look for crashes, hangs, wrong exit codes or status codes, silent wrong output.
3. **Stress it** beyond the harness: larger inputs or more load, scaling of time and memory.
4. **Review the code**: structure, readability, idiomatic use of
   {{TECH_LABEL}}, delivered tests (does `scripts/test.sh` really test?),
   security, and how easy a change would be. Check the README's claims.
5. **Score** each criterion 0–10 against `RUBRIC.md`, from evidence you
   reproduced, and write the scorecard (`bench-qa-scorecard` skill, which has
   the exact format and a validator). Criteria you score:

{{CATEGORIES}}

Treat hard-coded outputs, special-cased examples or a fake test script as a
critical issue. Work efficiently; finish with a two-line summary of your verdict,
then the line `MODEL_ID: <your exact model ID>`.
