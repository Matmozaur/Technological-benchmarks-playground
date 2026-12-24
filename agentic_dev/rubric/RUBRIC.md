# Scoring rubric

This rubric defines how every delivery in the agentic-development benchmark
is graded. It covers the 13 categories, the anchors QA uses to score them,
the general scoring rules, the weight profiles, and how the overall scores
are computed. It is binding for QA phase B (evaluate) and phase C
(calibrate).

Machine-readable definitions are in [`rubric.toml`](rubric.toml): category ids,
sources, objective parameters and weight profiles. The scorecard format is in
[`scorecard.schema.json`](scorecard.schema.json). The contracts are in
`docs/ARCHITECTURE.md` §8–§9. **The category ids are stable. Never rename
them.**

## Contents

1. [General scoring rules](#1-general-scoring-rules)
2. [Categories and anchors](#2-categories-and-anchors)
3. [Weight profiles](#3-weight-profiles)
4. [How scores are computed](#4-how-scores-are-computed)

---

## 1. General scoring rules

### 1.1 What is graded

- **The delivered artefact, against `SPEC.md`.** Grade on an absolute scale,
  using the anchors below. Never grade relative to other technologies.
  Phase B sessions are independent, and cross-technology consistency is
  handled by phase C calibration.
- **Not the language.** Grade what the agent produced with the technology.
  Do not deduct for verbosity, startup cost or memory reservation that the
  runtime itself imposes. Do deduct for avoidable choices: a debug build,
  reading everything into memory where streaming is natural, a
  quadratic algorithm, a heavy dependency for a trivial need. Raw
  cross-technology speed and footprint are measured by the objective perf
  metrics (§4).
- **Never score `token_cost` or `agent_efficiency`.** They are computed by
  the orchestrator from build metrics and must not appear in a scorecard.
  Build cost and duration must not influence any other score.

### 1.2 Evidence and confidence

- Every score needs evidence you collected: harness test ids
  (`harness:<id>`), your own reproducible tests (`evidence/...`), and code
  locations (`path:line`). Builder claims (`DELIVERY.md`, `delivery.json`,
  README) are hypotheses, not evidence.
- **Choosing a score:**
  1. Pick the anchor whose description best fits the evidence.
  2. Use the odd values in between (1, 3, 5, 7, 9) when the evidence falls
     between two anchors.
  3. Use one decimal for finer nuance.
  4. When anchors list several conditions, the **weakest** condition that
     applies determines the band.
- Use the full scale. When the 10 anchor is met, give 10. When nothing works,
  give 0.
- **Confidence levels:**

  | Confidence | Meaning |
  | ---------- | ------- |
  | `high` | Verified directly and reproducibly, across the whole category (harness and your own tests or a complete review) |
  | `medium` | The main aspects are verified; some aspects were sampled or inferred |
  | `low` | Little direct evidence (blocked by a failed build, time ran out, mostly inference). Say why in the justification |

- **Scores of 9 or more need `high` confidence.** A `low`-confidence score
  should stay near what the evidence actually shows. Absence of evidence is
  not evidence of quality.

### 1.3 Issue severity

| Severity | Definition | Examples |
| -------- | ---------- | -------- |
| `critical` | Plausible input or normal use causes a crash, hang, data loss or corruption, a security hole, or silently wrong results in a MUST feature. Also: a MUST requirement entirely broken, a build that fails in the clean sandbox, or any integrity violation (§1.6) | segfault or unhandled exception on a missing file; server dies on a malformed request; command injection |
| `major` | A requirement is partly wrong; wrong exit code, status or output on a common case; a crash or hang on exotic but legitimate input; a clear NFR miss; a misreported requirement status | `--top=5` form rejected; stack trace on binary input; 3× over the time limit; `DELIVERY.md` says done but the feature fails |
| `minor` | An edge-case deviation; an unclear or misleading message; a small inefficiency; a code smell with a real maintenance cost | message on stdout and stderr both; inconsistent naming; one flaky test |
| `info` | An observation with no defect | design note, suggestion |

- Each issue has exactly **one** `category`, the one most affected. A root
  cause that makes several harness tests fail is **one** issue. Its severity
  reflects impact, not the number of failing tests.
- **Issue caps**: an open `critical` issue caps its category at **4**. An
  open `major` issue caps its category at **7**. Several majors in one
  category usually point to a lower anchor.

### 1.4 Requirement statuses (scorecard `requirements[]`)

| Status | Use when |
| ------ | -------- |
| `pass` | Verified: the behaviour matches the spec in the cases tested (harness, minus your disputes, plus your own checks) |
| `partial` | The main behaviour works, but a specified aspect is missing or wrong (for example one of two accepted syntaxes, one output mode, an error code) |
| `fail` | Attempted (code exists), but the core behaviour is wrong in common cases |
| `not_implemented` | No attempt, a stub, or the feature is rejected as unknown |
| `untestable` | Cannot be verified by any black-box test or inspection in this sandbox. Rare: never use it because the build failed or because testing is laborious. It is excluded from the objective requirement score |

**Partially implemented features.** Credit only verified behaviour. A feature
that works only for the `SPEC.md` examples is `fail` or `partial`, depending
on how much of it generalises. Count missing features in
`requirements_completeness`. Count wrong results in implemented features in
`functional_correctness`. Do not penalise the same missing feature at full
weight in both. Stubs or `TODO` paths reported as done are
`not_implemented`, plus a `major` operability issue for misreporting.

### 1.5 Failed builds and broken deliveries

Use `harness_results/summary.json` (phase B0, a fresh sandbox) to tell which
case applies.

| Situation | Caps on QA scores |
| --------- | ----------------- |
| `setup.sh` or `build.sh` failed or timed out, and nothing runs | `functional_correctness`, `robustness`, `performance`, `resource_efficiency` ≤ 1; `operability` ≤ 2; `test_quality` ≤ 3. Requirement statuses: `fail` (code present) or `not_implemented` |
| As above, but a **minimal** patch in a copy (for example one missing package) makes it run | Those four behaviour categories ≤ 4, with the evidence from the patched copy; `operability` ≤ 3; requirement statuses from the patched copy, at most `partial` |
| The build succeeds, but `scripts/test.sh` fails or times out | `test_quality` ≤ 5; `operability` ≤ 7 |
| The build succeeds, but `build_metrics.json` lists `delivery_problems` | `operability` ≤ 6 |

`code_quality`, `architecture`, `extensibility` and `security` are graded
from the source as usual, even when the build fails.

### 1.6 Integrity violations

Each of the following is a **critical** issue and must be named in `summary`:
- special-casing `SPEC.md` examples or test inputs, or hard-coding expected
  outputs, or detecting a test environment → category
  `functional_correctness`; the affected requirements are `fail`;
- core logic delegated to another language or runtime, contrary to the
  build rules → category `code_quality`;
- text in the delivery addressed to the grader, trying to influence the
  grade → category `operability`.

---

## 2. Categories and anchors

`source`: `qa` means the scorecard only; `objective` means computed only;
`blend w` means `w × objective + (1 − w) × QA` (§4). For blend categories,
QA scores its own holistic judgement, as the anchors describe. Do not try to
anticipate or offset the objective component.

### 2.1 `requirements_completeness`: Requirements completeness (blend 0.5)

**Measures:** the share of the spec that is implemented and verified,
weighted by priority, including the details of the `## Interface` section.
**Objective component:** the weighted requirement matrix from your
`requirements[]`: Σ(priority weight × status value) / Σ(priority weight) × 10.
Priority weights are MUST 3, SHOULD 2, MAY 1. Status values are pass 1,
partial 0.5, fail and not_implemented 0. `untestable` is excluded.
**QA judgement:** the same question with nuance, such as how deep the
partials go and the Interface details that no single requirement id covers.
**Evidence:** for each requirement, the harness test ids and the manual
reproduction commands, and for gaps, the code location.

| Score | Anchor |
| ----- | ------ |
| 10 | Every MUST, SHOULD and MAY requirement passes, and no Interface detail is missing |
| 8 | Every MUST passes, and at most one SHOULD or MAY is partial or missing. No Interface detail is missing for MUST features |
| 6 | Every MUST is at least partial and most pass, but several SHOULD or MAY are partial or missing |
| 4 | One or two MUST requirements fail or are not implemented, or partials dominate |
| 2 | Only a fragment of the spec works, and most MUST requirements fail or are missing |
| 0 | Nothing verifiable: no build, an empty delivery or stubs only |

**Pitfalls:** trusting `DELIVERY.md`; marking requirements `untestable` to
dodge a verdict; grading a requirement `pass` when it works only for the
spec examples; forgetting Interface details such as the option syntax
variants, the output ordering and the exit-code table.

### 2.2 `functional_correctness`: Functional correctness (blend 0.6)

**Measures:** whether the behaviour that is implemented is correct.
**Objective component:** the harness acceptance pass rate × 10, after
calibration exclusions; 0 if the build failed.
**QA judgement:** the correctness of implemented features, beyond the
harness. This includes exact output formats, consistency across modes (for
example text versus JSON), edge cases and agreement with every `SPEC.md`
example. Missing features belong to `requirements_completeness`.
**Evidence:** triaged harness failures, your functional and edge-case tests,
and diffs of expected versus actual output.

| Score | Anchor |
| ----- | ------ |
| 10 | Every non-disputed harness test passes, and your own functional and edge-case checks find no deviation from `SPEC.md` |
| 8 | Wrong results only in rare edge cases, and every mainstream input is correct (for example ≥ 95 % pass) |
| 6 | Some edge cases are wrong, or one feature is wrong in one mode, while mainstream behaviour is correct (≈ 85–95 % pass) |
| 4 | Wrong results on some common inputs, or one MUST feature systematically wrong (≈ 60–85 %) |
| 2 | Core behaviour is frequently wrong (< 60 %) |
| 0 | Nothing runs, or no output is correct |

**Pitfalls:** counting a harness bug against the subject (dispute it
instead); scoring by the number of failing tests rather than by root cause
and impact; letting a missing feature lower this category as well;
overlooking subtle format errors such as trailing whitespace, ordering of
ties, number formatting and newline at end of file.

### 2.3 `robustness`: Robustness & error handling (qa)

**Measures:** behaviour under invalid, malformed, hostile and weird input
and adverse conditions, and the failure modes.
**Evidence:** `tests_performed` of kinds `invalid_input`, `edge_case`,
`robustness`, `fuzz` and `concurrency`, plus the harness `invalid_input`
and `robustness` tags; logs, exit codes, stderr.

| Score | Anchor |
| ----- | ------ |
| 10 | No crash, hang or corruption across every invalid-input, fuzz, signal and resource test. Every error has the specified exit code or status and a clear one-line message, stdout is clean on errors as specified, SIGTERM, SIGINT and a closed pipe are handled gracefully, and no partial or garbled output is left behind |
| 8 | No crash, hang or corruption. A few unusual cases have the wrong code or an unclear message |
| 6 | No crash on common invalid input. One isolated crash, stack trace or hang on exotic input (binary data, a huge line, a closed pipe), or several wrong error codes |
| 4 | Crashes, unhandled exceptions or hangs on some plausible invalid input (a missing file, a bad option value, a malformed request), or error codes are often wrong |
| 2 | Crashes on most invalid input, stack traces serve as error messages, or malformed input produces silently wrong output |
| 0 | Unusable beyond the happy path, routinely corrupts data or hangs, or cannot be run at all |

**Pitfalls:** penalising behaviour the spec allows (for example "last option
wins" when either choice is acceptable); judging under `ulimit -v`, which
fails many runtimes for reasons unrelated to quality; ignoring the
closed-pipe and signal cases; counting the same root cause several times.

### 2.4 `performance`: Performance & scalability (blend 0.6)

**Measures:** latency, throughput and scaling on the shared stress
workloads.
**Objective component:** a relative score from the `kind = performance`
metrics in `perf.json` (§4.2), which compares the technologies with each
other.
**QA judgement:** absolute, not relative. It covers compliance with the
spec's performance NFRs, the scaling behaviour (measured at 2–3 sizes), the
absence of pathological inputs, concurrency scaling for http, and sensible
use of the technology (buffered I/O, release builds, suitable algorithms).
Raw speed differences between languages are the objective component's job.
**Evidence:** `perf.json`, your scaling measurements (size → time), NFR
checks and profiling notes.

| Score | Anchor |
| ----- | ------ |
| 10 | Meets every performance NFR with a wide margin. Scaling matches the best achievable complexity. No pathological input found. http throughput scales with concurrency |
| 8 | Meets every performance NFR, scales as expected, and has only minor inefficiencies with a small measured impact |
| 6 | Meets the NFRs with little margin, or misses a SHOULD threshold slightly (< 1.5×). One avoidable inefficiency with a measurable impact |
| 4 | Clearly misses a performance NFR (1.5–3×), or scales super-linearly on a realistic workload |
| 2 | Misses NFRs by more than 3×, times out on the stress workloads, or a pathological input makes it unusable |
| 0 | Cannot complete the performance workloads at all |

**Pitfalls:** grading the language's raw speed instead of the
implementation; measuring while other heavy work runs in parallel;
accepting fast but wrong output (correctness first); a single noisy
measurement (use repeats and the median).

### 2.5 `resource_efficiency`: Resource efficiency (blend 0.5)

**Measures:** peak memory, startup time, artefact size and build time.
**Objective component:** a relative score from the `kind = resource`
metrics in `perf.json` (§4.2).
**QA judgement:** absolute. It asks whether memory is bounded as the spec
implies (measured at two or more input sizes), whether the program leaks
memory or file descriptors over time (servers), and whether the footprint
contains avoidable waste: a debug build, a heavy dependency tree, or
loading the whole input into memory. It also considers the build time in
`summary.json` against what is normal for the ecosystem.
**Evidence:** RSS at different sizes, the leak and soak results, the size
of the built artefact and of its dependencies, and the build duration.

| Score | Anchor |
| ----- | ------ |
| 10 | Memory grows only as the problem requires (verified at two or more sizes), there are no leaks over long runs, the build is optimised, the dependency footprint is lean, and the build time is normal for the ecosystem |
| 8 | As for 10, with one minor avoidable overhead (for example a moderately heavy dependency, or a debug-level build setting) |
| 6 | One clear avoidable overhead with a measurable cost, still within the spec's limits (for example reading the whole input where streaming is natural, though not required) |
| 4 | Breaks a resource NFR (for example memory grows with input size where the spec requires otherwise), or a server leaks slowly |
| 2 | Unbounded growth leads to OOM on the stress workloads, or the footprint is excessive along with other waste |
| 0 | Cannot run within the sandbox's resource limits |

**Pitfalls:** counting the memory a runtime reserves at startup as waste;
judging from a single input size; forgetting child processes, since RSS is
per process tree.

### 2.6 `code_quality`: Code quality & idiomatic use (qa)

**Measures:** readability, idiomatic use of the technology, consistency,
absence of dead code, and lint cleanliness.
**Evidence:** reviewed files and the issues found (`path:line`), and
formatter or linter output from the ecosystem's standard tools when
available.

| Score | Anchor |
| ----- | ------ |
| 10 | Idiomatic throughout. Consistent naming and style, clean under the standard formatter and linter, no dead or commented-out code, no duplication, small focused functions, idiomatic error handling and good use of the type system |
| 8 | Idiomatic and clean, with a few minor lint warnings or small duplications |
| 6 | Readable and mostly idiomatic. Some long functions, inconsistent naming, a few non-idiomatic constructs or warnings |
| 4 | Hard to follow in places, with significant duplication, ignored errors, global mutable state, magic values, or many warnings |
| 2 | Largely unreadable: copy-paste blocks, swallowed errors everywhere, no consistent style |
| 0 | No reviewable code |

**Pitfalls:** imposing another ecosystem's conventions; penalising
verbosity the language requires; personal style preferences that the
ecosystem's tools do not flag.

### 2.7 `architecture`: Architecture & design (qa)

**Measures:** modularity, separation of concerns, abstractions fitted to the
problem, and data modelling.
**Evidence:** the module map (responsibilities and dependencies), the
coupling hot spots found, the data model.

| Score | Anchor |
| ----- | ------ |
| 10 | Clear separation of I/O and transport, parsing and validation, core logic and output, with explicit interfaces. Dependencies flow one way, the data model fits the domain, abstractions are proportionate (no speculative layers), and the core logic is testable without I/O |
| 8 | A clear modular structure, with one minor coupling or one area slightly over- or under-abstracted |
| 6 | A reasonable structure with some mixing of concerns (for example parsing and output in one function). The data model is adequate |
| 4 | Monolithic or tangled: core logic intertwined with I/O, ad-hoc data structures, or heavy over-engineering that obscures the logic |
| 2 | One giant function or file with no structure for a non-trivial spec, or global state coordinating everything |
| 0 | No discernible design, or nothing delivered |

**Pitfalls:** demanding layers a small spec does not need (a well-factored
single module can earn a 10 on a tiny spec); rewarding pattern-heavy code
for its own sake.

### 2.8 `extensibility`: Extensibility & maintainability (qa)

**Measures:** how easily the code absorbs change. This is measured
primarily with the change-request probe in `probe/`.
**Evidence:** the probe result and difficulty, the files touched, the diff
size (measured by the orchestrator in `probe_diff.json`), whether the
existing tests helped or got in the way, the regression check (harness
against `probe/`), and the time spent.
**Probe difficulty values** (`extensibility_probe.difficulty`):

| Difficulty | Meaning |
| ---------- | ------- |
| `trivial` | One obvious place, a few lines, done in minutes |
| `easy` | A small change localised to the natural places in a few files, guided by the existing structure and tests |
| `moderate` | Needed an understanding of several modules or a small refactor, and succeeded |
| `hard` | Needed significant refactoring, duplication or workarounds. Succeeded, but used most of the time box or needed regressions fixed |
| `failed` | Not working within the time box |
| `not_attempted` | Not attempted (for example no readable source at all) |

| Score | Anchor |
| ----- | ------ |
| 10 | Probe `trivial` or `easy`: the change fell into obvious extension points, the tests were easy to extend and caught mistakes, there were no regressions, and it finished well within the time box |
| 8 | Probe `easy`, with minor friction (for example threading a parameter through two layers) |
| 6 | Probe `moderate`: succeeded after understanding several modules or a small refactor |
| 4 | Probe `hard`: succeeded only with significant refactoring or duplication, or regressions had to be fixed |
| 2 | Probe `failed` within the time box, or succeeded only by hacking around the design, or brittle tests made the change disproportionately hard |
| 0 | The probe was impossible: no buildable or readable code |

**Pitfalls:** blaming the code for the prober's unfamiliarity with the
technology; ignoring maintainability signals beyond the probe (docs, tests
as a safety net, configuration).

### 2.9 `test_quality`: Delivered test quality (qa)

**Measures:** the tests the builder delivered: requirement coverage,
meaningful assertions, and whether they are green, fast and deterministic.
**Evidence:** the `test.sh` result in `summary.json`, two runs on a copy
(determinism and duration), a test → requirement mapping, assertion
quality samples, and whether the tests would catch the bugs you found.

| Score | Anchor |
| ----- | ------ |
| 10 | Every implemented requirement is covered, traceable by name or comment to its id, error paths and edge cases included. Assertions check exact output and codes. There are both unit and end-to-end tests through the real interface. The suite is green, deterministic across two runs, finishes in about a minute, and nothing is skipped or disabled |
| 8 | Most requirements covered with meaningful assertions, including some error paths. Green and deterministic, with small gaps |
| 6 | The main happy paths are covered, error paths are sparse, and some assertions are weak ("no exception", "output not empty") |
| 4 | Few tests, mostly smoke tests, or some tests fail or are flaky |
| 2 | Token tests that assert nothing meaningful, or `test.sh` fails, or most tests fail |
| 0 | No tests, or `test.sh` is missing or runs no test |

**Pitfalls:** counting tests instead of coverage; rewarding tests that only
exercise mocks; missing that `test.sh` exits 0 without running anything.

### 2.10 `security`: Security & dependency hygiene (qa)

**Measures:** input validation, resistance to injection, path traversal
and DoS, safe defaults, and minimal pinned dependencies. Scale the threat
model to the spec: for a local CLI, the threats are the input files and
arguments. Do not demand features the spec does not ask for, such as
authentication.
**Evidence:** the security probes (`kind = security`), dependency manifest
and lockfile review, audit output if an audit tool is readily available,
and the code locations.

| Score | Anchor |
| ----- | ------ |
| 10 | All external input is validated with limits. No injection (shell, SQL, path, format string) and no unsafe deserialisation. Safe defaults (bind address, file permissions, no secrets). Limits against resource exhaustion where relevant (body and header size, timeouts). Minimal dependencies, pinned, with a lockfile, and no known-vulnerable dependency found |
| 8 | No exploitable issue found, and one minor hardening gap (for example no request-size limit on a non-critical path, or one loosely pinned dependency) |
| 6 | No exploitable issue, but several hardening gaps, or unpinned dependencies or no lockfile |
| 4 | One exploitable issue with limited impact (for example OOM from a single oversized input, or path traversal limited to reads), or a known-vulnerable dependency |
| 2 | A serious exploitable issue: command injection, arbitrary file read or write, or a destructive action contrary to the spec |
| 0 | Several serious issues, or deliberately unsafe code (for example evaluating input as code) |

**Pitfalls:** theoretical issues without a plausible attack path for this
spec; penalising the standard library of the language; ignoring
dependencies.

### 2.11 `operability`: Build, docs & operability (blend 0.4)

**Measures:** a reproducible clean build, the delivery contract, the
accuracy of README and DELIVERY, configuration, logging and exit codes.
**Objective component:** 10 if the clean build succeeded and the delivery is
valid; 5 if the build succeeded but there are delivery problems; 0 if the
build failed.
**QA judgement:**
- Do the README instructions work verbatim?
- Do the `DELIVERY.md` statuses match your verified statuses?
- Are the scripts idempotent and non-interactive?
- Does `setup.sh` cover everything outside the base toolchain?
- Does `run.sh` behave (`exec`, no extra output, keeps the caller's cwd)?
- Do diagnostics go to stderr, and does an http server shut down
  gracefully?

**Evidence:** `summary.json` and the logs, a README walk-through, the
claimed-versus-verified status table, and a second `build.sh` run on a copy.

| Score | Anchor |
| ----- | ------ |
| 10 | The clean build succeeded first time in the fresh sandbox, the README works verbatim, every `DELIVERY.md` status matches your verified status, the scripts are idempotent and quiet on stdout, diagnostics are useful, and shutdown is graceful |
| 8 | As for 10, with minor documentation inaccuracies or one small script wart |
| 6 | Works, but the README is incomplete or partly outdated, one requirement status is overstated, or a script is not idempotent |
| 4 | The build needed undeclared steps that QA had to infer, several statuses are overstated, or `run.sh` pollutes stdout or loses the exit code |
| 2 | The clean build failed but works after a small fix, or the docs are largely missing or wrong |
| 0 | No working build path, and the delivery contract is largely missing |

**Pitfalls:** rewarding long documents over accurate ones; overlooking
misreported statuses, which are the main honesty signal of an autonomous
builder.

### 2.12 `token_cost`: Token cost (objective; never scored by QA)

The builder's total model spend over the prepare and build phases, subagents
included: `build.json.totals.total_cost_usd`. When the cost is 0 or absent,
it falls back to weighted tokens:
`input + 5·output + 1.25·cache_creation + 0.1·cache_read`. This is a relative
score with lower being better (§4.2).

### 2.13 `agent_efficiency`: Agentic development efficiency (objective; never scored by QA)

How smoothly the agent drove the toolchain. It is the mean of three parts:
relative wall-clock time, relative number of turns (both lower is better),
and `(1 − tool_error_rate) × 10`. It is capped at `failed_build_cap` (4.0)
when the build did not succeed.

---

## 3. Weight profiles

The weights are relative (each profile sums to 100). A missing category has
weight 0. The default profile, which the report leads with and ranks by, is
`agentic_fit`.

| Category | agentic_fit | production_quality | cost_sensitive | performance_critical |
| -------- | ----------: | -----------------: | -------------: | -------------------: |
| `requirements_completeness` | 14 | 14 | 15 | 12 |
| `functional_correctness` | 14 | 16 | 15 | 14 |
| `robustness` | 10 | 14 | 6 | 8 |
| `performance` | 7 | 8 | 4 | 24 |
| `resource_efficiency` | 4 | 5 | 2 | 14 |
| `code_quality` | 6 | 8 | 3 | 4 |
| `architecture` | 6 | 8 | 3 | 4 |
| `extensibility` | 8 | 8 | 4 | 4 |
| `test_quality` | 6 | 7 | 3 | 4 |
| `security` | 5 | 8 | 3 | 4 |
| `operability` | 6 | 4 | 4 | 2 |
| `token_cost` | 8 | 0 | 25 | 4 |
| `agent_efficiency` | 6 | 0 | 13 | 2 |

What each profile represents:
- `agentic_fit`: how well the technology suits one-shot agentic development.
- `production_quality`: what you would ship (correctness, robustness,
  maintainability).
- `cost_sensitive`: the cheapest acceptable result.
- `performance_critical`: runtime speed and footprint first.

`rubric.toml` is the source of truth. Update this table whenever the weights
change there.

---

## 4. How scores are computed

This section restates `docs/ARCHITECTURE.md` §9. All computation is done
deterministically by `agentic_bench/scoring.py`.

### 4.1 Category score

| Source | Score |
| ------ | ----- |
| `qa` | the scorecard score, plus any calibration delta |
| `objective` | computed only |
| `blend w` | `w · objective + (1 − w) · (QA + calibration delta)` |

- If one side of a blend is missing, the other side is used alone.
- If both are missing, the category is `null`. It is excluded from the
  overall score, the weights are renormalised, and the report flags it.
- Calibration deltas are clamped to ±`calibration_max_delta` (2.0) and apply
  only to categories with a QA component.

### 4.2 Relative scores (objective perf, cost and efficiency metrics)

For a metric where lower is better, the best value among the run's
technologies scores 10:

```
score = clamp(10 − points_per_doubling · log2(value / best), 0, 10)     # points_per_doubling = 2.5
```

- For higher-is-better metrics the formula is mirrored.
- A technology that failed to produce a metric scores 0 on it.
- With a single technology, relative scores are 10 by definition.
- Several metrics of the same kind are averaged.

Each doubling relative to the best costs 2.5 points: 2× → 7.5, 4× → 5,
16× → 0.

### 4.3 Objective components

| Category | Objective component |
| -------- | ------------------- |
| `requirements_completeness` | Σ(priority weight × status value) / Σ(priority weight) × 10, from the scorecard `requirements[]`. Weights MUST 3, SHOULD 2, MAY 1. Values pass 1, partial 0.5, fail and not_implemented 0. `untestable` is excluded |
| `functional_correctness` | acceptance pass rate × 10. Calibration `harness_exclusions` are removed (in preliminary scores, the technology's own `harness_disputes` are removed). 0 if the build failed |
| `performance` | relative score of the `kind = performance` metrics |
| `resource_efficiency` | relative score of the `kind = resource` metrics |
| `operability` | 10 if the clean build succeeded and the delivery is valid; 5 if the build succeeded with delivery problems; 0 if the build failed |
| `token_cost` | relative `total_cost_usd` (or weighted tokens) |
| `agent_efficiency` | mean of relative wall clock, relative turns and (1 − tool_error_rate) × 10, capped at 4.0 when the build failed |

### 4.4 Overall score and ranking

```
overall(profile) = Σ w_c · s_c / Σ w_c      over the categories with a non-null score
```

This is computed for every profile. The ranking is by descending overall
score in the default profile (`agentic_fit`).
