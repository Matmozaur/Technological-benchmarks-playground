---
name: bench-qa-code-review
description: Benchmark QA review of a delivered build's source in subject/ for the scorecard categories code_quality, architecture, extensibility, test_quality, security and operability - what to read, red flags, per-ecosystem idiom checks, running whatever standard linters exist (on a copy), dependency hygiene (lockfiles, pinning, count), judging the delivered tests (green? meaningful assertions? requirement coverage?) and verifying README/DELIVERY.md claims - with bundled inventory.py and lint.py. Use when grading the design and code of an agentic_bench build (not for reviewing your own diff).
argument-hint: "[category]"
---

# Code review for the QA scorecard

You review a finished delivery the way a senior engineer would review a hand-over: is it
correct-looking, idiomatic, well-structured for **this** problem size, tested, safe and
operable? Every finding needs a location (`file:line`) and an impact. You judge the build,
not the language: an idiomatic solution in any technology can score 10.

Scripts (stdlib): `${CLAUDE_SKILL_DIR}/scripts/inventory.py`, `${CLAUDE_SKILL_DIR}/scripts/lint.py`.

## Procedure (≈ 20-40 min)

1. **Context**: `SPEC.md`, `subject/README.md`, `subject/DELIVERY.md`, `subject/delivery.json`,
   `build_metrics.json` (LOC, extensions the builder added), `harness_results/summary.json`,
   `harness_results/{build,test}.log`.
2. **Inventory** (read-only):
   `python3 "${CLAUDE_SKILL_DIR}/scripts/inventory.py" subject --spec SPEC.md --out evidence/code-reviewer/inventory.json`
   -> LOC per language, largest files, test files / cases / assertion-like calls, requirement
   ids referenced by tests, manifests / dependency counts / unpinned versions / lockfiles,
   TODO markers, and `risky_patterns` with `file:line` (candidates to read, not verdicts).
3. **Linters** (on a temp copy - never in `subject/`):
   `python3 "${CLAUDE_SKILL_DIR}/scripts/lint.py" subject evidence/code-reviewer/lint --build-log harness_results/build.log`
   Runs what is installed (ruff/pyflakes/compileall, go vet/gofmt/staticcheck, cargo clippy/fmt,
   tsc/eslint/prettier from the project, checkstyle/pmd/ktlint/detekt, dotnet format, cppcheck,
   rubocop, php -l, mix format, zig fmt, swiftlint, hlint, dart analyze, shellcheck, bash -n) and
   counts build-log warnings for every ecosystem. **A missing tool is never the subject's
   fault** - read the code instead. Open the logs; judge real findings, ignore pure style noise.
4. **Read the code** along the main path: entry point -> argument/request parsing -> core logic
   -> output/persistence -> error handling. Then the tests. Then the scripts.
5. **Verify claims**: every "done" in DELIVERY.md / delivery.json against harness results and
   the code ("streams input" -> does it read incrementally? "validates input" -> where?).
   Overclaiming is an `operability` finding (minor, major when a MUST is claimed done but absent).
6. Write `evidence/code-reviewer/review.md` (per category: observations with `file:line`) and
   findings in scorecard shape (see below).

## What to look at, per category

**code_quality** - readability (names, function size: > ~60-80 lines or deep nesting is a
smell), consistency, duplication, dead/commented-out code, magic numbers, error handling that
is consistent and informative, lint/format cleanliness, idiomatic use of the language and its
standard library (table below). Red flags: copy-pasted blocks, catch-all error swallowing,
stringly-typed data, global mutable state, warnings ignored at build.

**architecture** - separation of concerns (parsing / domain logic / I/O / presentation),
dependency direction (core does not depend on I/O details), data model fits the problem,
streaming/concurrency model fits the NFRs, abstractions sized to the problem. Penalise both
extremes: a 600-line god file *and* enterprise layering (factories, interfaces with one
implementation, DI containers) for a 300-line tool.

**extensibility** - mainly the change-request probe (extensibility-probe skill); from review:
coupling (how many places would a new option/endpoint touch?), hard-coded constants, tests
that make change safe, configuration points.

**test_quality** - delivered tests:
* Do they run green? `harness_results/summary.json` `builder_tests` + `test.log`. Optionally
  re-run on a copy twice (`cp -a subject /tmp/qa/t && cd /tmp/qa/t && timeout 600 bash scripts/test.sh`)
  to check determinism and speed.
* Count and kind (inventory): unit vs end-to-end, cases per requirement, negative/edge cases.
* Assertions: do tests check **behaviour** (exact outputs, exit codes, status codes) or only
  "no exception"? Tests that assert nothing, test only mocks, are skipped/disabled, sleep, or
  need the network are red flags.
* Requirement coverage: map tests to SPEC ids (`requirement_refs` in the inventory helps, but
  read the tests - names and assertions matter more than comments).
* Uses the ecosystem's standard test framework; `scripts/test.sh` runs all of them.
* A coverage tool may be used on a copy if it is already installed and quick; never required.

**security** - input validation at the boundary; injection (shell/SQL/template/format) and
path handling (traversal where paths are confined); unbounded reads/allocations driven by input
(body size, line length, collection sizes) and algorithmic DoS; unsafe deserialization;
secrets in the repo; debug endpoints, permissive CORS, verbose error pages leaking internals;
TLS verification disabled. Dependencies: count (fewer is better for a small spec), versions
pinned, a lockfile committed for ecosystems that have one, no abandoned/typosquat-looking
packages, no install-time scripts fetching from the network. Run an offline audit tool only if
it is already installed (`pip-audit`, `npm audit --offline`, `cargo audit`, `govulncheck`).

**operability** - clean build from scratch works (B0 did it: `summary.json` build exit code +
duration; read `build.log` for warnings and network fetches), scripts robust (`set -euo pipefail`,
`cd "$(dirname "$0")/.."`, no absolute host paths, idempotent setup), `run.sh` forwards args,
stdin and exit codes (`exec`), http: `$PORT`, `/health`, graceful SIGTERM; logs to stderr, not
stdout; meaningful exit codes and messages; configuration via flags/env as specified; README
accurate (try 2-3 documented commands on a copy); DELIVERY.md honest; build time and artifact
size reasonable.

## Idiom checks per ecosystem (same depth for every technology)

| Ecosystem | Look for | Red flags |
| --------- | -------- | --------- |
| Python | type hints, `pathlib`, context managers, `argparse`, generators for streaming, `pyproject.toml` | bare `except:`, mutable default args, `read()` of whole input when streaming is required |
| Go | `gofmt`, errors returned and wrapped (`%w`), small packages, `bufio` streaming, `context` for servers | ignored errors (`_ =`), `panic` for control flow, goroutine leaks, data races |
| Rust | `Result` + `?`, clippy-clean, borrowing over cloning, `BufRead` streaming | `unwrap()`/`expect()` on input paths, needless `clone()`, `unsafe` without a comment |
| Java / Kotlin | try-with-resources / `use`, immutability, records/data classes, standard build tool | raw types, catching `Exception` broadly, static mutable singletons, reading all into memory |
| JavaScript / TypeScript | `strict` TS, `async/await` with error handling, streams for big input, lockfile | `any`, unhandled promise rejections, sync I/O in servers, `eval` |
| C# / .NET | nullable enabled, `using`/`IDisposable`, async all the way, `System.Text.Json` | `async void`, swallowed exceptions, blocking on tasks (`.Result`) |
| C / C++ | RAII / smart pointers (C++), bounds-checked I/O, `-Wall -Wextra` clean, sanitizer-friendly | `strcpy`/`sprintf`/`gets`, unchecked `malloc`/`fread`, UB-prone casts, leaks |
| Others (Ruby, PHP, Elixir, Swift, Zig, Haskell, ...) | the language's formatter/linter conventions, standard project layout, stdlib streaming APIs | the same classes of problem: swallowed errors, whole-input buffering, unsafe eval/exec |

## Findings format

Return / write findings in scorecard shape (the lead merges them):

```json
{"tests_performed": [
   {"name": "lint: go vet + gofmt", "kind": "review", "result": "pass", "details": "0 findings (evidence/code-reviewer/lint/summary.json)"},
   {"name": "delivered tests", "kind": "review", "result": "warn", "details": "18 tests green in 0.6 s; none for FR-6 / IR-1"}],
 "issues": [
   {"severity": "minor", "category": "code_quality", "title": "Write errors ignored",
    "details": "main.go:88 discards the error of w.Flush(); a full disk loses output silently.",
    "evidence": "subject/main.go:88"}]}
```

Severity: `critical` (security hole, data loss by design, build broken), `major` (missing
error handling on a main path, untested core logic, tests red, architecture that blocks
obvious change, unpinned dependency sprawl), `minor` (smells, lint findings with real cost,
small inaccuracies in docs), `info`. Categories: `code_quality`, `architecture`,
`extensibility`, `test_quality`, `security`, `operability`.
