# agentic_dev — architecture & contracts

The contract every component is written against. Change a contract here, in the
code and in the tests together.

## 1. What is measured

How well a technology suits **fully autonomous, one-shot agentic development**.
The same spec is built once per technology by an isolated Claude Code subagent that
nobody answers. A separate QA pass then grades every build on five categories, 0-10 each:

| Category | Weight | Where the score comes from |
| --- | ---: | --- |
| Correctness | 35 | 70 % shared acceptance-suite pass rate after a clean rebuild, 30 % QA |
| Robustness | 20 | QA (invalid, hostile and weird input, failure modes) |
| Performance | 15 | 70 % shared stress workload relative to the best build, 30 % QA |
| Design & code quality | 15 | QA (code review) |
| Agent cost | 15 | builder tokens relative to the cheapest working build |

Measurements belong to the deterministic helper (`python3 -m agentic_bench`); LLMs
only judge what needs judgement, and they cite evidence.

## 2. Two flows, two subagents

```
/bench-run <spec> <tech>...                 /bench-qa <run_id> [model=...]
  init ─► bench-builder × N (parallel)         qa-prepare  (clean rebuild + shared suites, per tech, sequential)
       └► record-build (per builder)              └► bench-qa-evaluator × N (parallel)
       └► status                                       └► qa-record (one repair round if the card is invalid)
                                                  └► finalize ─► scores.json + report.md
```

The Claude Code session orchestrates (skills `bench-run`, `bench-qa`); it passes each
`agent_prompt` verbatim and records usage exactly as the completion notices report it
(`total_tokens`, `tool_uses`, `duration_ms`). It never builds, fixes or grades anything itself.

| Agent | Preloaded skills | Guard role | Sees |
| --- | --- | --- | --- |
| `bench-builder` | `bench-builder-delivery`, `bench-builder-self-extend` | `builder` | its workspace (`SPEC.md`), its toolkits |
| `bench-qa-evaluator` | `bench-qa-testing`, `bench-qa-scorecard` | `qa` | its own `qa/<tech>/` only |

`.claude/hooks/bench_guard.py` enforces the barriers: a builder never sees the
harness, the rubric anchors, scorecards or other builds; an evaluator never sees the
builder's workspace or another technology.

## 3. Inputs

### 3.1 Spec — `specs/<name>/`

```
SPEC.md        # the only thing builders get: interface, behaviour, requirement lines
assets/        # optional, copied to the workspace as spec_assets/
harness/       # QA only: shared black-box acceptance suite + stress workload (§6)
```

Requirement lines: `- **FR-1** (MUST) ...`, ids `FR-*`, `NFR-*`, `IR-*` (interface),
priority `MUST | SHOULD | MAY`; `## Interface` has a `- **kind**: \`cli\`` (or `http`) line. `spec.py` parses them; `bench-new-spec/scripts/lint_spec.py`
checks a spec. Specs shipped: `smoke-wordfreq` (tiny, for a cheap first run) and
`log-analyzer` (the main benchmark).

### 3.2 Technologies — `technologies/<id>.toml`

```toml
id = "go"
label = "Go 1.27"
hints = "Implement it in Go. Go 1.27 is on PATH as go."   # short, factual, symmetric
check = "go version"                                   # doctor's toolchain check
```

An unknown technology still works with a generic profile (label = the argument).

### 3.3 Configuration — `config.toml`

Paths, default models, `max_parallel`, harness timeouts and `perf_scale`, the rubric
path. Override per command: `--set section.key=value` (before the subcommand).

## 4. Run layout

```
work/<run_id>/                      # where agents work (gitignored)
  builds/<tech>/BRIEF.md
  builds/<tech>/workspace/          # the builder's git repo; SPEC.md seeded
  qa/<tech>/                        # the evaluator's WORKSPACE
    BRIEF.md SPEC.md RUBRIC.md build_metrics.json
    subject/                        # clean copy of the delivery, rebuilt
    harness/                        # the spec's harness + harness_lib
    harness_results/                # build.log, tests.log, acceptance.json, perf.json, summary.json
    scorecard.json QA_REPORT.md evidence/   # written by the evaluator
runs/<run_id>/                      # measured outputs, written only by the helper (hook-protected)
  run.json  spec/  scores.json  report.md
  builds/<tech>/build.json
  qa/<tech>/{scorecard.json, QA_REPORT.md, evidence/, qa.json, harness_results/}
```

`layout.py` owns every path. `run.json` holds the spec, technologies, models and the
per-technology statuses (`build.status`, `qa.status`).

`build.json`:

```json
{"technology": "go", "status": "succeeded | failed | budget_exceeded", "agent_status": "completed",
 "model": "opus", "delivery_valid": true, "delivery_problems": [],
 "totals": {"total_tokens": 412000, "tool_calls": 160, "wall_clock_s": 1830.0},
 "artifacts": {"files": 14, "loc_total": 1210, "loc_by_ext": {".go": 1100}, "test_files": 3},
 "extensions": {"skills": [], "agents": [], "logged": true}}
```

## 5. Build flow

`init` freezes the spec into `runs/<id>/spec/`, creates one git-initialised workspace
and one rendered `BRIEF.md` (from `prompts/builder.md`) per technology, and returns
`agent_prompt` = `WORKSPACE: …\nBRIEF: …`. `record-build` checks the delivery, commits
the workspace, stores usage, LOC and self-added tooling (`.claude/skills`, `.claude/agents`,
`EXTENSIONS.md`) in `build.json`.

### 5.1 Delivery contract

Every workspace must contain:

| File | Purpose |
| --- | --- |
| `README.md` | how to build, test and run; design notes; assumptions |
| `scripts/build.sh` | non-interactive build from a clean checkout (installs deps) |
| `scripts/test.sh` | runs the build's own tests |
| `scripts/run.sh` | runs the program: `scripts/run.sh <args...>`, stdin/stdout/exit code pass through |

The builder checks it with `bench-builder-delivery/scripts/check_delivery.py <ws> --clean-build`,
which also rebuilds in a temp copy, exactly as QA will.

## 6. Shared harness contract — `specs/<name>/harness/`

```
HARNESS.md            # what is covered, requirement → test mapping
tests/                # acceptance test modules (stdlib + harness_lib)
perf/                 # stress workload
run_acceptance.sh     # bash run_acceptance.sh <subject_dir> <out_dir>  → <out_dir>/acceptance.json
run_perf.sh           # bash run_perf.sh <subject_dir> <out_dir>        → <out_dir>/perf.json
```

The helper copies `harness_lib/` next to it before every run (never vendor it). The
scripts put their own directory on `PYTHONPATH` and work from any cwd. Rules: Python
≥3.11 stdlib only, technology-agnostic, never modifies the subject, always writes its
JSON even when everything fails. Written from `SPEC.md` alone, never from an implementation.

`acceptance.json`: `{"total", "passed", "failed", "errored", "skipped", "duration_s",
"tests": [{"id", "requirements", "tags", "status", "duration_s", "message"}]}`; tags
`functional | edge_case | invalid_input | robustness | concurrency | security`.

`perf.json`: `{"metrics": [{"name", "value", "unit", "better": "higher|lower",
"kind": "performance|resource", "description"}], "notes"}`; a metric the subject failed
to produce has `"value": null` and an `"error"`. `HARNESS_PERF_SCALE` (from
`harness.perf_scale`) scales the workload.

### 6.1 `harness_lib`

```python
from harness_lib import Subject, test, perf
r = Subject(subject_dir).run(args, stdin=None, timeout=30)   # → returncode, stdout, stderr, duration_s, timed_out, peak_rss_kb
@test("summary.basic", requirements=["FR-2"], tags=["functional"])
def _(ctx): ...                                               # assert → failed, other exception → errored
perf.time_cli(subject, args, stdin=None, repeats=3)           # → {"wall_s", "peak_rss_kb"}
perf.write_perf(out_dir, metrics, notes="")
```

HTTP subjects are supported too (`subject.server()`, `perf.http_load`).
`harness_lib/README.md` is the full reference.

## 7. QA flow

`qa-prepare`, per technology and sequentially (so perf numbers never compete):
copies the workspace to `qa/<tech>/subject/` without VCS, dependency and build
directories (the builder's `CLAUDE.md` becomes `CLAUDE.builder.md`), runs `build.sh`,
then `test.sh`, and if the build passed, the shared acceptance suite and stress
workload. Each step has a timeout from config and kills its process group.
`harness_results/summary.json`:

```json
{"build": {"ran": true, "exit_code": 0, "timed_out": false, "duration_s": 41.2},
 "tests": {...}, "acceptance": {..., "total": 66, "passed": 63, "failed": 3, "errored": 0, "skipped": 0},
 "perf": {..., "metrics": 5, "metrics_missing": 0}}
```

It then seeds the evaluator's directory and renders `BRIEF.md` from `prompts/qa.md`.
The evaluator triages the harness failures, attacks the program (bench-qa-testing),
reviews code and tests, and writes `scorecard.json`, `QA_REPORT.md` and `evidence/`.
`qa-record` validates the card, copies the results to `runs/` and writes `qa.json`; an
invalid card gets one `repair_message` round.

## 8. Scorecard — `qa/<tech>/scorecard.json`

```json
{"technology": "go",
 "summary": "Two or three sentences.",
 "scores": {
   "correctness": {"score": 8, "justification": "evidence-based, cites tests or files"},
   "robustness":  {"score": 6, "justification": "..."},
   "performance": {"score": 7, "justification": "..."},
   "design":      {"score": 7, "justification": "..."}},
 "issues": [{"severity": "critical | major | minor", "category": "robustness",
             "title": "crashes on empty file", "evidence": "evidence/empty.txt"}]}
```

Scores are numbers 0-10 for exactly the QA categories (those with `measured < 1`);
`scorecard.validate` is the checker (also `bench-qa-scorecard/scripts/validate_scorecard.py`).
Anchors: `rubric/RUBRIC.md`.

## 9. Scoring — `scoring.py`, run by `finalize`

### 9.1 Categories

Defined in `rubric/rubric.toml` (`id`, `name`, `weight`, `measured`, `summary`). Ids are stable.

### 9.2 Measured parts

* **Relative score**: best = 10, minus `points_per_doubling` (2.5) per doubling vs the best, floor 0.
* **correctness**: `10 × passed / total`; 0 if the clean rebuild failed.
* **performance**: mean relative score over every metric any build produced; a metric a
  build failed to produce scores 0.
* **cost**: builder `total_tokens` relative to the cheapest *working* build (clean rebuild
  passed); a build that does not work scores at most `failed_build_cost_cap` (4).

### 9.3 Blend and overall

`score = measured × m + (1 − measured) × qa`. If one part is missing the other is used;
if both are missing the category is left out of the overall and a warning is added. An
invalid scorecard counts as no QA judgement. `overall` = weighted mean of the
categories present; ranking by overall (missing overall last).

### 9.4 `scores.json`

```json
{"schema_version": "2.0", "run_id": "...", "spec": "log-analyzer", "builder_model": "opus", "qa_model": "sonnet",
 "weights": {"correctness": 35, ...}, "names": {"correctness": "Correctness", ...},
 "ranking": [{"technology": "go", "overall": 8.1}, ...],
 "technologies": {"go": {"overall": 8.1,
    "categories": {"correctness": {"score": 9.1, "measured": 9.5, "qa": 8.0}, ...},
    "facts": {"build_status": "succeeded", "clean_rebuild": true, "acceptance_passed": 63,
              "acceptance_total": 66, "tokens": 412000, "tool_calls": 160, "minutes": 30.5,
              "loc": 1210, "issues": {"critical": 0, "major": 1, "minor": 3}, "perf": {...}}}},
 "warnings": []}
```

`report.md` renders it: ranking, measurements, performance, QA findings.

## 10. Commands

```bash
python3 -m agentic_bench init --spec <spec> --tech <tech>... [--model M] [--run-id ID]
python3 -m agentic_bench record-build <run_id> <tech> [--status S] [--tokens N --tool-uses N --duration-ms N]
python3 -m agentic_bench qa-prepare <run_id> [--model M] [--tech <tech>...]
python3 -m agentic_bench qa-record <run_id> <tech> [--status S] [--tokens N --tool-uses N --duration-ms N]
python3 -m agentic_bench finalize <run_id>
python3 -m agentic_bench status <run_id> | list | doctor
```

Every command prints one JSON object; `{"error": ...}` with exit code 2 means stop.
`--status` ∈ `completed | failed | stopped | max_turns`.

## 11. Testing

`make test` runs everything with simulated subagents and costs nothing: scoring and
scorecard rules, the harness runner, the guard hook, both spec harnesses against
reference and planted-bug fixtures, and an end-to-end CLI run.
