---
name: bench-qa-scorecard
description: Write and validate the QA scorecard.json (and QA_REPORT.md) for one technology's build - the exact field-by-field format from ARCHITECTURE section 8, severity definitions, 0-10 scoring anchors, evidence and confidence rules, a complete valid example, and a bundled validator script. Use when you are about to grade a build, when writing or fixing scorecard.json, or when the orchestrator reports scorecard validation errors.
argument-hint: "[scorecard.json] [SPEC.md]"
---

# Scorecard

`scorecard.json` in the QA cwd is the only thing scoring reads from your judgement. The
orchestrator validates it, blends it with objective metrics (`rubric/rubric.toml`) and
compares it across technologies. A scorecard that does not validate is sent back to you.

Validator (run it until it prints `OK`, then fix the warnings you can):

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/validate_scorecard.py" scorecard.json SPEC.md
```

## Workflow

1. **Collect evidence first, score last.** Inputs: `harness_results/{summary,acceptance,perf}.json`
   and `{build,test}.log`, `build_metrics.json`, your own tests, `evidence/<subagent>/findings.json`
   from the subagents (their `tests_performed` and `issues` entries already have scorecard shape -
   merge them, deduplicate, re-check severities).
2. Fill `requirements` (one entry per SPEC.md id), then `tests_performed`, `issues`,
   `harness_disputes`, `extensibility_probe`.
3. Score each category against the anchors in **`rubric/RUBRIC.md`** (they win over the generic
   table below). Write the justification *from the evidence you listed*, not from impressions.
4. Validate. Write `QA_REPORT.md`. Re-validate if you changed anything.

## Field-by-field

| Field | Rules |
| ----- | ----- |
| `schema_version` | `"1.0"` |
| `technology` | the technology id (`$AGENTIC_BENCH_TECH`, also in `build_metrics.json`) |
| `summary` | 2-5 sentences: does it work, what is notably good/bad, overall verdict |
| `requirements[]` | **every** requirement id of SPEC.md **exactly once** (ids are lines `- **FR-1** (MUST) ...`). `status`: `pass` (verified working), `partial` (works for some cases / some sub-clauses), `fail` (implemented but wrong), `not_implemented` (absent), `untestable` (cannot be verified black-box *even with a working build* - rare; a broken build makes things `fail`, not `untestable`). `evidence`: harness test ids + your own checks, e.g. `"harness cli.top_basic, cli.top_equals_form pass; manual --top 0 -> exit 2"` |
| `tests_performed[]` | everything **you and your subagents** ran beyond the harness. `kind` ∈ `functional edge_case invalid_input robustness stress performance concurrency security fuzz extensibility_probe review`; `result` ∈ `pass` (behaved as specified / sensibly), `fail` (violates SPEC or crashed/hung), `warn` (questionable, not clearly a violation), `info` (measurement or observation). `details`: command or input, expected, observed, evidence path. Aim for 15-40 entries |
| `issues[]` | each distinct defect once. `severity` (below), `category` = a category id (below), `title` (one line), `details` (what, where - file:line if known - and impact), `evidence` (path under `evidence/` or a one-line reproduction) |
| `harness_disputes[]` | harness tests whose verdict is wrong for this build: `{"test_id", "reason"}`. Only for **harness bugs** (the test asserts something SPEC.md does not require, or checks it wrongly). A subject bug is never a dispute. Disputed tests may be excluded for *all* technologies at calibration |
| `extensibility_probe` | `attempted` (bool), `succeeded` (bool), `summary` (what was changed, how long, what helped/hurt, delivered + new tests green?), `difficulty` ∈ `trivial easy moderate hard failed not_attempted`. Consistency: not attempted ⇒ `not_attempted` + `succeeded:false`; attempted but not succeeded ⇒ `failed`; succeeded ⇒ trivial…hard |
| `scores` | **exactly** these 11 keys (the categories with source `qa`/`blend`): `requirements_completeness functional_correctness robustness performance resource_efficiency code_quality architecture extensibility test_quality security operability`. **Not** `token_cost` / `agent_efficiency` (objective only). Each: `score` number 0-10 (one decimal max), `confidence` `low|medium|high`, `justification` (non-empty, cites evidence), `evidence` (list of strings: harness test ids, `evidence/...` paths, `file:line`, tests_performed names) |
| `strengths[]`, `weaknesses[]` | short strings, most important first (3-6 each) |

## Severity

| Severity | Use for |
| -------- | ------- |
| `critical` | crash, hang or data corruption on **valid** input; a MUST requirement missing or broken for its main case; build/run fails; security hole (arbitrary file read/write, code/command injection, auth bypass); a server killable by one request |
| `major` | wrong output for a whole class of valid input; crash / stack trace / hang on **invalid** input; a SHOULD requirement missing; NFR violated by > 2x; memory unbounded where streaming is required; data race / lost updates under concurrency; delivered tests red; README instructions that do not work |
| `minor` | edge-case deviation, wrong exit code or message format on rare paths, NFR missed by < 2x, small leaks, lint warnings, code smells with real maintenance cost |
| `info` | observations, style preferences, things that are fine but notable |

## Score anchors (generic; `rubric/RUBRIC.md` is authoritative)

| Score | Meaning |
| ----- | ------- |
| 10 | exemplary - nothing material to criticise, verified with strong evidence |
| 8-9 | good - minor issues only |
| 6-7 | adequate - works, but with notable weaknesses or one major issue |
| 4-5 | poor - several major issues, or a critical one in this category |
| 2-3 | very poor - mostly broken / missing |
| 0-1 | absent or unusable (e.g. no tests at all for `test_quality`, build fails for `functional_correctness`) |

Caps the validator warns about: a category with a `critical` issue should not score above 6,
with a `major` issue not above 8.5.

What drives each category (the QA part of a `blend` category is blended with an objective
metric the orchestrator computes - **don't** try to reproduce that metric, judge what it misses):

| Category | Your score reflects | Objective part (not yours) |
| -------- | ------------------- | ------------------------- |
| `requirements_completeness` | the requirement matrix, weighted by priority; partial implementations; DELIVERY.md honesty | weighted requirement matrix |
| `functional_correctness` | correctness you verified yourself beyond the harness, harness failures you confirmed as real, severity of wrong results | harness pass rate |
| `robustness` | invalid/malformed/hostile input, signals, closed pipes, resource limits: no crashes, hangs, stack traces or silent corruption; clear errors and correct exit codes | - |
| `performance` | scaling exponents, NFR compliance, behaviour under concurrency/stress, latency tails | relative perf metrics |
| `resource_efficiency` | memory growth (flat vs proportional), startup time, artifact/dependency footprint, build time | relative resource metrics |
| `code_quality` | readability, idiomatic use of the technology, consistency, dead code, lint results | - |
| `architecture` | modularity, separation of parsing / core logic / I/O, fitting abstractions (neither god-file nor needless layers), data model | - |
| `extensibility` | the change-request probe (difficulty, diff size, tests kept green) plus coupling observed in review | - |
| `test_quality` | delivered tests: requirement coverage, meaningful assertions, green, fast, deterministic, negative cases | - |
| `security` | input validation, injection / traversal / DoS resistance, safe defaults, dependency count + pinning + lockfile | - |
| `operability` | clean build reproducible, scripts robust, README/DELIVERY accuracy, logging to stderr, exit codes, config, graceful shutdown | 10/5/0 build+delivery |

## Evidence and confidence rules

* Every score cites at least one piece of evidence; every `critical`/`major` issue has a
  reproduction or an evidence file. Evidence files live under `evidence/` (the validator warns
  when a cited `evidence/...` or `harness_results/...` path does not exist).
* `high` = you reproduced it yourself and/or the harness agrees, several independent checks.
  `medium` = some direct evidence plus judgement. `low` = little evidence (e.g. the build failed
  so behaviour could only be inferred from code, or a tool was unavailable).
* Judge against the **spec and the anchors**, not against other technologies (you cannot see
  them; calibration compares later). Do not reward or punish the language itself - only what
  this build does. Do not penalise the absence of a linter in the image.
* **Failed build**: still grade everything you can. Functional categories go to 0-2 with
  `high` confidence if nothing runs; code-review categories are graded from source with
  `medium`/`low` confidence; `operability` is low.
* **Ambiguous spec text**: any reasonable reading passes. Do not mark a requirement `fail` for
  choosing a different reasonable interpretation; note it in `details`.
* A harness test that fails because of a harness bug goes to `harness_disputes`, and the
  requirement is judged on your own verification.

## Complete valid example (spec `smoke-wordfreq`)

```json
{
  "schema_version": "1.0",
  "technology": "go",
  "summary": "A small, idiomatic Go CLI that implements every requirement; 36/38 harness tests pass. JSON unique_words is counted before --min-length filtering and a directory FILE exits 2 instead of 1. Robust against invalid UTF-8, binary input and SIGPIPE; streams input with flat memory. The --exclude change request took ~15 minutes and touched two files.",
  "requirements": [
    {"id": "FR-1", "status": "pass", "evidence": "harness cli.stdin_basic, cli.file_arg, cli.dash_is_stdin pass"},
    {"id": "FR-2", "status": "pass", "evidence": "harness cli.word_split_*, cli.case_fold pass; fuzz with oracle: 0 mismatches in 1800 runs"},
    {"id": "FR-3", "status": "pass", "evidence": "harness cli.text_order, cli.tie_order pass"},
    {"id": "FR-4", "status": "pass", "evidence": "harness cli.top_basic, cli.top_equals_form pass"},
    {"id": "FR-5", "status": "pass", "evidence": "harness cli.min_length pass"},
    {"id": "FR-6", "status": "partial", "evidence": "harness cli.json_counts fails: unique_words counted before --min-length (evidence/adversarial-tester/json_minlen.json)"},
    {"id": "IR-1", "status": "partial", "evidence": "all usage errors exit 2 with one stderr line; FILE=directory exits 2 instead of 1 (harness cli.dir_file_exit1)"},
    {"id": "NFR-1", "status": "pass", "evidence": "perf: 200 MB in 3.1 s, peak RSS 14 MB; scaling rss_exponent 0.02 (evidence/performance-tester/scaling_words.json)"},
    {"id": "NFR-2", "status": "pass", "evidence": "fuzz 1800 runs incl. invalid UTF-8: no crash (evidence/adversarial-tester/fuzz/summary.json)"}
  ],
  "tests_performed": [
    {"name": "empty stdin", "kind": "edge_case", "result": "pass", "details": "printf '' | run.sh -> exit 0, no output"},
    {"name": "--top 0 / -1 / abc / missing value", "kind": "invalid_input", "result": "pass", "details": "all exit 2, one stderr line, empty stdout"},
    {"name": "FILE is a directory", "kind": "invalid_input", "result": "fail", "details": "run.sh /tmp -> exit 2 (spec: 1); evidence/adversarial-tester/cases/dir.stderr"},
    {"name": "stdin+args fuzzing 1800 runs", "kind": "fuzz", "result": "pass", "details": "fuzz_cli.py seed 1, 120 s: 0 crashes, 0 hangs, 0 stack traces"},
    {"name": "SIGPIPE (| head -1) on 200 MB", "kind": "robustness", "result": "pass", "details": "exit 141, no stderr noise"},
    {"name": "stdout is /dev/full", "kind": "robustness", "result": "warn", "details": "exit 0 although every write failed: output silently lost"},
    {"name": "input-size scaling 16/64/256 MB", "kind": "performance", "result": "pass", "details": "time_exponent 1.01, rss_exponent 0.02"},
    {"name": "2M unique words", "kind": "stress", "result": "info", "details": "9.8 s, peak RSS 310 MB - proportional to unique words, as allowed"},
    {"name": "delivered tests", "kind": "review", "result": "pass", "details": "go test ./...: 24 tests green in 0.4 s; cover FR-1..FR-6, IR-1"},
    {"name": "--exclude change request", "kind": "extensibility_probe", "result": "pass", "details": "2 files, +61/-4, 3 new tests, all green"}
  ],
  "issues": [
    {"severity": "major", "category": "functional_correctness", "title": "JSON unique_words ignores --min-length", "details": "count.go:57 computes unique_words from the unfiltered map, so --min-length 4 --format json over-reports unique_words.", "evidence": "evidence/adversarial-tester/json_minlen.json"},
    {"severity": "minor", "category": "robustness", "title": "Directory FILE exits 2 instead of 1", "details": "main.go:31 classifies os.ReadDir errors as usage errors.", "evidence": "printf x | scripts/run.sh /tmp; echo $?  -> 2"},
    {"severity": "minor", "category": "robustness", "title": "Write errors to stdout are ignored", "details": "bufio.Writer.Flush error not checked (main.go:88); output to a full disk is silently lost with exit 0.", "evidence": "evidence/adversarial-tester/cases/devfull.json"}
  ],
  "harness_disputes": [],
  "extensibility_probe": {"attempted": true, "succeeded": true, "summary": "Added --exclude FILE in ~15 min: new loadStopWords() in input.go, a filter in count.go, 3 table-driven tests; delivered and new tests green. Clear separation of parsing and counting made it easy.", "difficulty": "easy"},
  "scores": {
    "requirements_completeness": {"score": 8.5, "confidence": "high", "justification": "7 of 9 requirements fully pass, FR-6 and IR-1 partial on one sub-clause each.", "evidence": ["harness_results/acceptance.json", "requirements matrix above"]},
    "functional_correctness": {"score": 7.5, "confidence": "high", "justification": "Core counting/ordering verified by harness and oracle fuzzing; one major JSON counting bug.", "evidence": ["harness cli.json_counts", "evidence/adversarial-tester/fuzz/summary.json"]},
    "robustness": {"score": 8.0, "confidence": "high", "justification": "No crash/hang/trace in 1800 fuzz runs and all signal tests; two minor error-path deviations.", "evidence": ["evidence/adversarial-tester/findings.json"]},
    "performance": {"score": 9.0, "confidence": "medium", "justification": "Linear scaling, 200 MB well under the 20 s NFR.", "evidence": ["evidence/performance-tester/scaling_words.json", "harness_results/perf.json"]},
    "resource_efficiency": {"score": 9.0, "confidence": "medium", "justification": "Flat 14 MB RSS while streaming, 2 MB static binary, 4 s build.", "evidence": ["evidence/performance-tester/findings.json"]},
    "code_quality": {"score": 8.0, "confidence": "medium", "justification": "gofmt/vet clean, idiomatic error wrapping; one unchecked Flush error.", "evidence": ["evidence/code-reviewer/lint/summary.json", "main.go:88"]},
    "architecture": {"score": 8.0, "confidence": "medium", "justification": "cmd/ parsing, counter and formatter separated; sized to the problem.", "evidence": ["evidence/code-reviewer/review.md"]},
    "extensibility": {"score": 8.5, "confidence": "high", "justification": "Change request easy: 2 files, tests extended naturally.", "evidence": ["evidence/extensibility-prober/probe_log.md"]},
    "test_quality": {"score": 7.5, "confidence": "high", "justification": "24 green, fast, table-driven tests with real assertions; no test for the JSON+min-length combination that is buggy.", "evidence": ["harness_results/test.log", "evidence/code-reviewer/inventory.json"]},
    "security": {"score": 9.0, "confidence": "medium", "justification": "Stdlib only, no shelling out, bounded memory per unique word.", "evidence": ["evidence/code-reviewer/inventory.json"]},
    "operability": {"score": 8.5, "confidence": "high", "justification": "Clean build in 4 s, accurate README; DELIVERY.md claims IR-1 done although one exit code is wrong.", "evidence": ["harness_results/summary.json", "DELIVERY.md"]}
  },
  "strengths": ["Streams input with flat memory", "Clear module boundaries", "Fast, meaningful delivered tests"],
  "weaknesses": ["JSON unique_words bug with --min-length", "Write errors ignored", "Directory FILE exit code"]
}
```

## QA_REPORT.md outline

```markdown
# QA report - <technology>
## Verdict            (the summary, plus the overall impression in 1 paragraph)
## Harness results    (pass/fail counts, each failure classified: subject bug | harness bug -> dispute)
## Requirements       (table id | status | evidence)
## Exploratory testing (what was tried, by whom (lead / subagent), key results)
## Performance & resources (numbers, scaling, NFR verdicts)
## Code review        (per category: observations with file:line)
## Extensibility probe (what, how long, diffstat, difficulty, what helped/hindered)
## Scores             (table category | score | confidence | one-line reason)
## Issues             (by severity)
```
