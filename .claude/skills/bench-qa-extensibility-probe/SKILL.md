---
name: bench-qa-extensibility-probe
description: Protocol for the extensibility probe of an agentic_bench build - implement CHANGE_REQUEST.md in probe/ (never in subject/) within a time-box, keep the delivered tests green and add tests for the change, rebuild with scripts/build.sh and run scripts/test.sh, verify the new behaviour black-box, and record difficulty (trivial|easy|moderate|hard|failed|not_attempted) with what helped or hindered. Use when attempting the change request or filling the scorecard's extensibility_probe.
argument-hint: "[minutes time-box]"
---

# Extensibility probe

A realistic change request is applied to a copy of the delivery. How hard it is - and how
much the code had to be bent - is the main evidence for the `extensibility` score. You are a
competent developer new to this code base: read, change, test, report. Do not gold-plate.

## Setup (already done by the orchestrator)

* `probe/` = copy of the delivered workspace with `git init` + a baseline commit. Work **only**
  here. `subject/` is never touched.
* `CHANGE_REQUEST.md` in the QA cwd: the change and its acceptance criteria.
* After the session the orchestrator records `git -C probe diff --shortstat` and the list of
  changed files into `probe_diff.json`. So: **do not commit** in `probe/` (a commit empties the
  diff), and make new files visible with `git -C probe add -N <file>` (intent-to-add; source
  and test files only - never build output).

## Protocol

Time-box: **~30-45 minutes of work / ~40 tool calls**. Stop when it is done or the box is
used up - "failed within the time-box" is a valid, informative result.

1. **Baseline** (record, don't fix):
   ```bash
   mkdir -p evidence/extensibility-prober && cd probe && git status --short | head   # must be clean
   timeout 1200 bash scripts/build.sh > ../evidence/extensibility-prober/baseline_build.log 2>&1; echo "build=$?"
   timeout 900  bash scripts/test.sh  > ../evidence/extensibility-prober/baseline_test.log  2>&1; echo "test=$?"
   ```
   If the baseline build fails and cannot be built at all -> `not_attempted` (say why). If
   baseline tests are red, note which; your goal is "no new failures".
2. **Orient** (≤ 10 min): README / DELIVERY.md, find where the change belongs (entry point,
   parsing, core, output, tests). Note how long it took to find the right places.
3. **Implement** the change following the existing structure and style. No refactoring beyond
   what the change needs; no unrelated fixes (if a pre-existing bug blocks you, make the
   minimal fix and record it).
4. **Tests**: extend the delivered test suite for the change (the acceptance criteria), using
   the project's existing framework and patterns. Keep every delivered test green.
5. **Rebuild and test**:
   ```bash
   timeout 1200 bash scripts/build.sh > ../evidence/extensibility-prober/build.log 2>&1; echo "build=$?"
   timeout 900  bash scripts/test.sh  > ../evidence/extensibility-prober/test.log  2>&1; echo "test=$?"
   ```
6. **Verify black-box** against CHANGE_REQUEST.md: run each acceptance criterion through
   `bash scripts/run.sh ...` (http: start it on a free port, query, stop it) and save the
   transcript to `evidence/extensibility-prober/verification.md`. Check the old behaviour is
   unchanged for a couple of existing cases.
7. **Make the diff measurable**: `git -C probe add -N <new source/test files>`;
   `git -C probe diff --shortstat > evidence/extensibility-prober/diffstat.txt`;
   `git -C probe status --short >> evidence/extensibility-prober/diffstat.txt`.
   Do not commit, do not delete build outputs others may need. If the build itself rewrote a
   tracked file (a lockfile, generated code), say so in the log - that part of the diff is not yours.
8. **Write** `evidence/extensibility-prober/probe_log.md`: time spent per step, files touched
   and why, difficulty, what helped, what hindered, test results before/after.

## Difficulty

| Value | Meaning |
| ----- | ------- |
| `trivial` | obvious single place, < ~10 min, tests extend naturally |
| `easy` | localised change in 1-3 files, structure clearly anticipates it, < ~20 min |
| `moderate` | several modules touched or a small refactor needed, some friction (coupling, unclear structure, slow build/test loop), done within the box |
| `hard` | substantial refactoring / fighting the design / many iterations, but done and green |
| `failed` | not finished within the box, or tests (old or new) red at the end |
| `not_attempted` | could not start: build broken beyond repair, no source, no time |

What helped / hindered - be concrete: clear module boundaries, single place for option
parsing, data model easy to extend, good tests as a safety net, fast build/test loop; or
hard-coded logic duplicated across files, parsing mixed into core logic, no tests, slow or
flaky build, missing docs, unfamiliar toolchain friction (record it, but judge the code, not
the language).

## Report (to the lead, and for the scorecard)

```json
{"extensibility_probe": {"attempted": true, "succeeded": true, "difficulty": "easy",
   "summary": "Added --exclude FILE in ~15 min: new load function in input.go, filter in count.go, 3 table tests; delivered 24 + new 3 tests green; diff 2 files +61/-4."},
 "tests_performed": [{"name": "--exclude change request", "kind": "extensibility_probe", "result": "pass",
   "details": "build ok, test.sh green (27 tests), acceptance criteria 1-4 verified via run.sh (evidence/extensibility-prober/verification.md)"}],
 "issues": [{"severity": "minor", "category": "extensibility", "title": "Option parsing duplicated",
   "details": "flags are parsed in main.go and again in config.go; the new flag had to be added twice.",
   "evidence": "evidence/extensibility-prober/probe_log.md"}]}
```

Consistency rules (validated): not attempted ⇒ `difficulty: not_attempted`, `succeeded: false`;
attempted but not done ⇒ `failed`; succeeded ⇒ one of trivial/easy/moderate/hard.
