# Phase B: evaluate the {{TECH_LABEL}} delivery

Follow the rules and the scorecard contract above. The deterministic
harness run has already finished:

{{HARNESS_SUMMARY}}

Rough budget split:

| Step | Share |
| ---- | ----- |
| orientation | ~5 % |
| harness triage | ~15 % |
| exploratory and stress testing | ~30 % |
| review | ~15 % |
| extensibility probe | ~20 % |
| scoring and writing | ~15 % |

Write a valid draft `scorecard.json` early (after step 2) and keep it
current, so that an interrupted evaluation still leaves a usable result.

## 1. Orient

Read the following:
- `SPEC.md`, `qa_notes.md`, `TEST_PLAN.md`, `CHANGE_REQUEST.md`;
- `rubric/RUBRIC.md` in full, and `rubric/scorecard.schema.json`;
- all of `harness_results/`, including the setup, build and test logs;
- `build_metrics.json`: `delivery_valid`, `delivery_problems`, `extensions`;
- `subject/delivery.json`, `README.md`, `DELIVERY.md`.

Then map the code: the file tree without dependency and build directories,
LOC per file, entry point, and where the tests live.

If setup or build failed: find the cause in the logs. To gather evidence you
may patch a **copy** minimally. Apply the failed-build caps in `RUBRIC.md`
either way.

## 2. Triage the harness results

For **every** failed or errored test:
1. Read the test's source in `harness/tests/`.
2. Reproduce it by hand against `subject/`, saving the command and output
   under `evidence/`.
3. Classify it:
   - **Subject bug**: the result feeds the requirement status and goes into
     an issue. Several failures with one root cause are one issue, with a
     severity that reflects the impact, not the count.
   - **Harness bug**: the test asserts something `SPEC.md` does not require,
     or is itself defective. Add it to `harness_disputes`, with a reason
     that cites the spec section. Judge the requirement by the real
     behaviour.
   - **Flaky or environmental**: re-run it on a copy. If it is
     nondeterministic, dispute it.

Spot-check that passing tests really exercised each requirement you will
mark `pass`. Look at `perf.json`: note any `null` metrics and find out why.

## 3. Exploratory, adversarial and stress testing

Record each test in `tests_performed`, using the kinds below.
`TEST_PLAN.md` § "Exploratory ideas" is a starting point. Go beyond the
harness and cover at least these kinds where the spec's interface allows:
- **invalid_input**: every specified error class, plus unspecified garbage:
  missing, empty or non-numeric values, unknown options or routes, malformed
  JSON and wrong types, unreadable paths, directories.
- **edge_case**: empty input, single item, boundary values, ties and
  ordering, Unicode and mixed case, CRLF, no trailing newline, a file named
  `-` or with spaces, a leading dash, very long arguments.
- **robustness** (weird behaviour): SIGINT or SIGTERM mid-run, a closed
  stdout (`| head -c1`), closed or blocked stdin, binary and NUL data,
  invalid UTF-8, a huge single line or token, a read-only working directory,
  malformed environment or configuration, repeated or conflicting options.
- **fuzz**: a quick stdlib generator with a fixed seed (saved in
  `evidence/`). Check invariants such as no crash or signal death, exit codes
  within the specified set, well-formed output, and nothing on stdout on
  error.
- **concurrency**: for http, parallel mixed requests, consistency and
  idempotency. For cli, concurrent invocations on shared input.
- **stress / performance**: scale past the harness at 2×, 4× and 8×. This
  establishes the complexity class and the breaking point, and shows whether
  memory stays flat or grows. Check every NFR threshold explicitly. For
  servers, run a soak: watch RSS drift and file-descriptor count
  (`/proc/<pid>/fd`) over time. Run perf and stress measurements **alone**,
  never concurrently with other heavy work.
- **security**: injection (shell, path, format), path traversal, oversized
  requests or headers, slow clients, unbounded allocation from one input.

Subagents (if available): `bench-qa-adversarial-tester`, `bench-qa-code-reviewer`
and `bench-qa-extensibility-prober` can run in parallel. Run
`bench-qa-performance-tester` alone. Brief each one with
exact paths, the read-only rule for `subject/`, timeouts, its own evidence
subfolder (`evidence/<agent-name>/`) and the expected return format:
`tests_performed`-style entries and issues with severity, category and
evidence. Each toolkit subagent also writes `evidence/<agent-name>/findings.json`,
already in scorecard shape: merge those entries after you have reproduced
the critical and major ones.

## 4. Review

Read the code. Do not just sample it.
- **code_quality**: idiom, naming, duplication, dead code, error handling.
  Run the ecosystem's formatter or linter if it is available or quick to
  add, on a copy.
- **architecture**: separation of concerns, data model, proportionality of
  abstractions.
- **test_quality**:
  - Do the tests trace to requirements and assert meaningfully?
  - Are error paths covered?
  - Run `scripts/test.sh` twice on a copy. Is it deterministic, and how long
    does it take?
  - Would the tests have caught the bugs you found?
- **security**: input validation, injection and traversal, resource limits,
  dependency hygiene (pinned versions, lockfile, number and weight of
  dependencies, an audit tool if one is readily available).
- **operability**:
  - Do the README instructions work verbatim?
  - Is `DELIVERY.md` honest? Compare each claimed status with your verified
    status.
  - Is `run.sh` clean (`exec`, no extra output, keeps the caller's cwd)?
  - Are the scripts idempotent? Are logging and exit codes right?
- **Integrity**: look for special-casing of spec examples, hard-coded
  outputs, test-detection logic, stubs or `TODO`s presented as done, and
  core logic delegated to another language.

## 5. Extensibility probe (time-box ≈ 20 % of the budget)

Work in `probe/` only. Implement `CHANGE_REQUEST.md` as a competent
maintainer new to this code would: follow the existing structure, and update
or add tests and docs. Then:
1. Build it with its own scripts.
2. Run its delivered tests.
3. Verify each acceptance criterion by hand.
4. Check for regressions with
   `bash harness/run_acceptance.sh probe "$(mktemp -d)"`.

Do **not** commit, and do not run `git reset`, `stash` or `clean` in
`probe/`: the workflow measures `git diff HEAD`, untracked files
included. Afterwards, delete untracked build outputs that `.gitignore` does
not cover (`git -C probe status --porcelain`). The diff should then contain
only your source, test and doc changes.

Record `attempted`, `succeeded`, `difficulty` and a `summary`. The summary
covers:
- the files touched;
- what made the change easy or hard (structure, coupling, tests as a safety
  net);
- regressions;
- roughly how much of the time box you used.

Difficulty definitions are in `RUBRIC.md` (extensibility). If you run out of
time, stop and record `failed` with what was missing.

## 6. Score

For each category listed in the rules above:
1. Re-read its anchors in `RUBRIC.md`.
2. Pick the anchor that best matches your evidence.
3. Adjust within the band for nuance.
4. Apply the general rules: issue caps, failed-build caps, the evidence
   needed for high scores.

For `blend` categories, give your own holistic judgement as the anchors
describe. The workflow combines it with the objective component, so do
not try to anticipate or offset that component.

Justifications are 2–4 sentences, concrete, and cite test ids, issue titles
and files. Set the requirement statuses from verified behaviour only.

## 7. Write the results

**`QA_REPORT.md`** has these sections:
1. Verdict, in 3–5 sentences.
2. Build and harness summary, with your triage.
3. Requirement table (`ID | status | evidence`).
4. Findings by severity. Each finding gets reproduction steps (exact
   command, input, expected versus actual) and an evidence path.
5. Exploratory and stress results, with the numbers.
6. Review notes per category.
7. Extensibility probe.
8. Score table with a one-line rationale each.
9. Harness disputes.

**`scorecard.json`** follows the contract above (field-by-field guide:
`/bench-qa-scorecard`, whose bundled `validate_scorecard.py` is a stricter
check you may also run). Validate it before finishing:

```bash
python3 - <<'EOF'
import json
sc = json.load(open("scorecard.json")); schema = json.load(open("rubric/scorecard.schema.json"))
try:
    import jsonschema; jsonschema.validate(sc, schema)
except ImportError:
    pass
missing = [k for k in schema["required"] if k not in sc]; assert not missing, missing
want = sorted(x.strip() for x in "{{REQUIREMENT_IDS}}".split(",") if x.strip())
got = sorted(r["id"] for r in sc["requirements"]); assert got == want, (got, want)
cats = set(schema["properties"]["scores"]["required"]); assert set(sc["scores"]) == cats, set(sc["scores"]) ^ cats
for k, v in sc["scores"].items():
    assert 0 <= v["score"] <= 10 and round(v["score"], 1) == v["score"] and v["justification"].strip(), k
assert sc["technology"] == "{{TECH_ID}}"
print("scorecard OK")
EOF
```

Before finishing, stop every process you started.

## 8. Finish

End with a summary of at most 10 lines:
- the requirement status counts;
- the scores;
- the top 3 issues;
- the probe result;
- harness disputes.

Do not ask anything.
