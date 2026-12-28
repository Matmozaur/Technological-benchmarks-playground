# agentic_dev — architecture & contracts

The contract every component is written against. Change a contract here, in the
code and in the tests together.

## 1. What is measured

How well a technology suits **fully autonomous, one-shot agentic development**.
The same spec is built once per technology by an isolated Claude Code subagent that
nobody answers. A separate QA pass then measures and evaluates every build. The
result is a **report of every metric side by side**:

| Group | Metrics | Source |
| --- | --- | --- |
| Correctness | delivery contract met, clean rebuild, own tests pass, shared acceptance pass rate | helper |
| Acceptance tests by tag | pass rate per test tag (functional, edge case, invalid input, …) | helper |
| QA evaluation | QA score (weighted, §9.1); correctness, robustness, performance, design (0-10 each, 0.1 steps); lag penalty and robustness minus it; issues score; issues by severity | QA evaluator (scores: helper) |
| Builder agent | cost, tokens, tool calls, time, lines of code, tooling it added | helper |
| Performance | program size (MB on disk after the clean rebuild), then every metric of the spec's stress workload (time, memory, throughput, fixed-rate latency, …) | helper |

Each metric is compared on its own: the best value is marked, and costs and
performance also get the ratio to the best. The **only composite is the QA score**
(`qa_score`, §9.1), the weighted mean of the evaluator's correctness, robustness (minus a lag penalty for a build that serves unacceptably slowly) and design scores and the issues score; performance is reported in its own section, metric by metric, with no composite, with the weights in `rubric/rubric.toml`. **No overall ranking.**

Measurements belong to the deterministic helper (`python3 -m agentic_bench`); LLMs
only judge what needs judgement, and they cite evidence.

## 2. Two flows, two subagents

```
/bench-run <spec> <tech>...                 /bench-qa <run_id> [model=... effort=...]
  init ─► bench-builder × N (parallel)         qa-prepare  (clean rebuild + shared suites, per tech, sequential)
       └► record-build (per builder)              └► bench-qa-evaluator × N (4 at a time)
       └► status                                       └► qa-record (one repair round if the card is invalid)
                                                  └► finalize ─► results.json + report.md/.html + charts
```

`/bench-full <spec> <tech>...` (skill `bench-full`) runs both flows back to back and then explains
the report. It only chains the two skills, so a run made with it is the same as one made in two steps.

The Claude Code session orchestrates (skills `bench-run`, `bench-qa`); it passes each
`agent_prompt` verbatim and records usage exactly as the completion notices report it
(`total_tokens`, `tool_uses`, `duration_ms`). `total_tokens` is only the final context size;
the tokens and cost in the report come from the builder's transcript (§5). It never builds, fixes or grades anything itself.

**Models.** Defaults: builders `sonnet`, evaluators `opus`, both at effort `medium`
(`build.*` / `qa.*` in `config.toml`; `--model`, `--effort` on `init` and `qa-prepare`).
The skill passes `model:` and `effort:` to every Agent call. The alias is not enough to
reproduce a run, so each subagent ends its final reply with `MODEL_ID: <id>`, the exact
model ID from its own system prompt (or `unknown`). The skill passes that line's value to
`record-build` / `qa-record --model-id`; the helper keeps it only if it looks like a
model ID, otherwise records `null`, and never derives it from the alias.

| Agent | Preloaded skills | Guard role | Sees |
| --- | --- | --- | --- |
| `bench-builder` | `bench-builder-delivery`, `bench-builder-self-extend` | `builder` | its workspace (`SPEC.md`), its toolkits |
| `bench-qa-evaluator` | `bench-qa-testing`, `bench-qa-scorecard` | `qa` | its own `qa/<tech>/` only |

`.claude/hooks/bench_guard.py` enforces the barriers: a builder never sees the
harness, the rubric anchors, scorecards or other builds; an evaluator never sees the
builder's workspace or another technology. It checks every tool: file paths, Bash commands
(following `cd` and simple variables to resolve relative paths), URLs, skills and prompts. MCP
tools, other agents' transcripts and the public copy of this repository are off limits to both.
What it cannot resolve, such as a path a script computes, it lets through.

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
`log-analyzer` (the main benchmark), `meeting-rooms` and `team-chess` (HTTP backends).

### 3.2 Technologies — `technologies/<id>.toml`

```toml
id = "go"
label = "Go 1.27"
hints = "Implement it in Go. Go 1.27 is on PATH as go."   # short, factual, symmetric
check = "go version"                                   # doctor's toolchain check
build_cache = []                                       # globs left out of program size (§7)
```

`build_cache` lists the technology's build caches and intermediates inside the
delivery, as globs relative to it (`**` for any depth), e.g. Rust
`["target/*/build", "target/*/deps", "target/*/incremental", "target/debug", …]`, C#
`["**/obj"]`, Python `["**/__pycache__", …]`. Only caches and intermediates belong
there, never outputs or installed dependencies. An unknown technology still works
with a generic profile (label = the argument, no `build_cache`).

### 3.3 Configuration — `config.toml`

Paths, default models and efforts, `max_parallel`, harness timeouts and `perf_scale`, the rubric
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
  run.json  spec/  results.json  report.md  report.html  charts/*.svg
  builds/<tech>/build.json
  qa/<tech>/{scorecard.json, QA_REPORT.md, evidence/, qa.json, harness_results/}
```

`layout.py` owns every path. `run.json` holds the spec, technologies, model aliases and
efforts (`build.model`, `build.effort`, `qa.model`, `qa.effort`), the per-technology
statuses (`build.status`, `qa.status`) and the reported exact model IDs
(`build.model_ids`, `qa.model_ids`: `{tech: id | null}`).

`build.json`:

```json
{"technology": "go", "status": "succeeded | failed | budget_exceeded", "agent_status": "completed",
 "model": "sonnet", "model_id": "claude-sonnet-5-6", "effort": "medium",
 "delivery_valid": true, "delivery_problems": [],
 "totals": {"context_tokens": 92000, "tool_calls": 160, "wall_clock_s": 1830.0},
 "usage": {"requests": 21, "helpers": 0, "input": 44, "cache_write": 104936, "cache_read": 1467512,
           "output": 55274, "total": 1627766, "cost_usd": 1.9238},
 "artifacts": {"files": 14, "loc_total": 1210, "loc_by_ext": {".go": 1100}, "test_files": 3},
 "extensions": {"skills": [], "agents": [], "logged": true}}
```

## 5. Build flow

`init` freezes the spec into `runs/<id>/spec/`, creates one git-initialised workspace
and one rendered `BRIEF.md` (from `prompts/builder.md`) per technology, and returns
`agent_prompt` = `WORKSPACE: …\nBRIEF: …`. `record-build` checks the delivery, commits
the workspace, stores usage, LOC and self-added tooling (`.claude/skills`, `.claude/agents`,
`EXTENSIONS.md`) in `build.json`. Lines of code leave out what git ignores and `vendor/`.

**Repeats.** `init --repeat N` (default `build.repeats`) creates N identical runs `<series>-r1` … `-rN`;
`run.json` holds the shared id as `series`. Each is built, graded and reported like any run; `spread` (§9.4)
then combines them.

**Usage** (`usage.py`). Claude Code writes one transcript per subagent
(`<transcripts_dir>/*/<session>/subagents/agent-<id>.jsonl` and `.meta.json`). The
builder's is the `bench-builder` whose prompt names this run's workspace (latest start,
most complete copy). Its tokens are summed over every request, each counted once, plus
those of the subagents it started. `cost_usd` applies `[prices]` in `config.toml` per
request; it is `null` if a model has no price. Without a transcript `usage` is `null`, the
metrics stay empty and `finalize` warns; the context size is never used instead.
`remeasure` repeats usage and LOC for recorded builds.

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
`functional | edge_case | invalid_input | robustness | concurrency | security | implied`.

`perf.json`: `{"metrics": [{"name", "value", "unit", "better": "higher|lower",
"kind": "performance|resource", "description"}], "notes"}`; a metric the subject failed
to produce has `"value": null` and an `"error"`. `HARNESS_PERF_SCALE` (from
`harness.perf_scale`) scales the workload. Every metric needs a `description` that
starts with what it is in plain words ("read latency: …"); the report prints it.

Latency of an HTTP service is only measured from a **fixed-rate (open-loop) load**,
`perf.http_load(..., rate=N)`: every build gets the same requests per second and a
latency counts from when the request was due. A closed-loop (back-to-back) load
measures throughput only; its latency is not comparable, because a slower server
gets less load and so a shorter queue. The load comes from several client processes, so that the
client is not the limit. Readiness is polled every 5 ms, the resolution of start-up times.

### 6.0 Implied requirements and open interfaces (optional)

* `HIDDEN.md`: requirement lines (`HR-*`) that follow from `SPEC.md` but are never shown to
  builders, each ending with `[what implies it]`. `spec.py` parses them into `run.json`
  (`spec.hidden_requirements`), their tests carry the tag `implied` (so the report shows
  their pass rate), the QA brief points to them and the report lists them.
* `adapter_template.py`: the builder designs the interface. The suites then call every build
  through an adapter that its evaluator writes (`qa/<tech>/adapter.py`, or `$HARNESS_ADAPTER`).
  It only translates; what the API cannot do stays `Unsupported` and fails. API design is half of
  the design criterion (`RUBRIC.md`). Flow: §7.1. `log-analyzer`, `meeting-rooms` and `team-chess` use both.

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
directories and without anything the builder's `.gitignore` names, such as an installed
`vendor/` (`util.copy_subject`; `check_delivery.py` copies the same files; the builder's
`CLAUDE.md` becomes `CLAUDE.builder.md`), runs `build.sh`,
measures the **program size** if it passed, then `test.sh`, and if the build passed, the shared acceptance suite and stress
workload. Each step has a timeout from config and kills its process group.
`--refresh-harness` first re-copies the QA-only `harness/` from `specs/<spec>/` into the
run's frozen spec, to fix a harness bug after the builds; it is refused when `SPEC.md`
changed (the builders' input must stay identical) and is recorded in `run.json`
(`harness_refreshed`).
`harness_results/summary.json`:

Program size (`util.program_size`): the bytes of every regular file of the rebuilt
`subject/` (sources, build outputs, installed dependencies such as a virtualenv)
except `.git`, the spec copies (`SPEC.md`, `spec_assets/`) and the profile's
`build_cache` globs (§3.2); symlinks are not followed, a hard-linked file counts
once. Taken right after `build.sh`, so test builds and caches from `test.sh` do not
count. Runtimes installed outside the delivery (the Python interpreter, the .NET
runtime) are not counted, so it is the size of what the delivery itself ships.

`harness_sha256` in `summary.json` and `results.json` is a fingerprint of the spec's harness plus
`harness_lib`: numbers measured with different fingerprints are not repeats of each other.

```json
{"harness_sha256": "9f2c…",
 "build": {"ran": true, "exit_code": 0, "timed_out": false, "duration_s": 41.2},
 "program_size": {"bytes": 6050000, "mb": 6.05, "files": 41, "excluded": [".git", "SPEC.md", "spec_assets", "..."]},
 "tests": {...}, "acceptance": {..., "total": 66, "passed": 63, "failed": 3, "errored": 0, "skipped": 0},
 "perf": {..., "metrics": 5, "metrics_missing": 0}}
```

Up to four evaluators grade at once (`qa.max_parallel = 4`). Their own stress tests share the
machine, so timings they take themselves include contention; set it to 1 for undisturbed ones.
The shared harness, which produces the reported performance metrics, still measures one build at
a time with no evaluator running.

It then seeds the evaluator's directory and renders `BRIEF.md` from `prompts/qa.md`.
The evaluator triages the harness failures, attacks the program (bench-qa-testing),
reviews code and tests, and writes `scorecard.json`, `QA_REPORT.md` and `evidence/`.
`qa-record` validates the card, copies the results to `runs/` and writes `qa.json`
(usage, `model`, `model_id`, `effort`); an
invalid card gets one `repair_message` round.

### 7.1 Open interface: two turns

`qa-prepare` runs only `build.sh` and `test.sh` and returns `needs_adapter: true`. The evaluator's
first turn writes `adapter.py` and ends with `ADAPTER READY`. When all are done, `qa-harness`
restores the harness, runs the shared suites through each adapter, one build at a time, and stores
the adapter as `harness_results/adapter.py` for audit. Its `message` starts the evaluator's second
turn: grading as usual. Until then the pass rate is `null`, not 0. A build whose
clean rebuild failed needs no adapter.

Run on graded builds, `qa-harness [--refresh-harness]` measures again for free with the current
harness. Grades and statuses stay, and `finalize` warns that they refer to the earlier measurement.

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

Scores are numbers 0-10 for exactly the four criteria in `rubric/rubric.toml`;
`scorecard.validate` is the checker (also `bench-qa-scorecard/scripts/validate_scorecard.py`).
Anchors: `rubric/RUBRIC.md`.

## 9. Results and report — `compare.py`, `report.py`, `charts.py`, run by `finalize`

### 9.1 Metrics

`compare.compute` turns `build.json`, `summary.json`, `acceptance.json`, `perf.json`
and the valid scorecards into a flat list of metrics (§1 lists them). Each metric:

```json
{"id": "cost_usd", "name": "Builder cost", "group": "Builder agent", "unit": "$",
 "better": "lower", "values": {"go": 0.72, "rust": 1.2, "python": null},
 "best": ["go"], "ratio": {"go": 1.0, "rust": 1.67}, "detail": {}, "description": ""}
```

* `better`: `higher`, `lower` or `null` (shown, not compared: build status, lines of
  code, tooling added). Booleans are better when true.
* `best`: the technologies with the best value (ties share it).
* `ratio`: for costs and performance only: how many times worse than the best.
* `detail`: extra text per value, e.g. `63/66` for pass rates.
* `qa_score` (group QA evaluation, 0-10, higher is better) = Σ wᵢ·cᵢ / Σ wᵢ over the
  components that have a value, `wᵢ` from `rubric.toml` `[score] weights`: the
  evaluator's correctness, robustness minus `lag_penalty`, and design; and
  `issues_score`. Performance is not a component. `null` without a valid scorecard.
  Computed only in `compare.qa_score`.
* `lag_penalty` (QA evaluation): for the perf metrics in `[lag] metrics` (serving speed:
  throughput, p99 latencies), take the build's worst `ratio` r; the penalty is
  `per_decade`·log10(r / `threshold`) when r > `threshold`, else 0, at most `max`.
  `compare.lag_penalties`; `qa_robustness_adj` is the robustness the QA score uses.
* Performance metrics have no composite: each is ranked on its own. Perf metrics named in
  `rubric.toml` `[performance] exclude` are not shown.
* `issues_score` (0-10) = max(0, 10 − Σ penalty per issue), penalties by severity in
  `[issues] penalty`. `compare.issues_score`.
* `program_size_mb` (group Performance): `summary.json` `program_size.mb` (see §7).
* `description`: what the metric measures in plain words; every metric has one, and
  the report prints it under the metric's name (HTML) or in "What the metrics mean" (Markdown).
* A missing input gives `null` and a warning. A build whose clean rebuild failed gets
  a 0 % acceptance pass rate. An invalid scorecard counts as no QA evaluation.

### 9.2 `results.json`

```json
{"schema_version": "3.0", "run_id": "...", "spec": "log-analyzer", "builder_model": "sonnet", "qa_model": "opus",
 "builder_effort": "medium", "qa_effort": "medium",
 "builder_model_ids": {"go": "claude-sonnet-5-6"}, "qa_model_ids": {"go": "claude-opus-5-5"},
 "technologies": ["python", "go", "rust"], "groups": ["Correctness", ...], "metrics": [...], "warnings": []}
```

### 9.3 Report

* Header (both formats): builder and QA model alias, exact model IDs as reported, effort.
* Both open with the task: the spec's H1 title and the overview paragraphs before
  its first `##` (`spec.describe`, read from the frozen `spec/SPEC.md`); the HTML
  also lists every requirement in a collapsible `<details>`.
* Every comparison lists the technologies from best to worst (`report.ranked`); nothing
  is bold. Metrics without a direction keep the run order.
* Both formats: the QA score with its components per technology (best first), "How the
  QA score is computed" (component weights, issue penalties, the perf formula and the
  weight of every perf metric, all from `rubric.toml`), the two charts, "QA score against
  cost and time" (QA score, pass rate, cost, time), "All metrics, best first" (per group,
  one row per metric with the technologies ranked; `×N` = times worse than the best) and
  "What the metrics mean". No QA findings section (they stay in each `qa/<tech>/`).
* `report.html` is self-contained (inline charts, each metric's description under its name);
  `report.md` links the charts from `charts/`. In the HTML, the QA score and every
  performance metric are also drawn as horizontal bars, best first (`report.bar_list`): a
  0-10 score against its scale with "N pt behind", any other metric as best / value with
  `×N`; equal values share a position. `report.md` keeps them as tables.
* `charts/*.svg`: stdlib SVG, light and dark mode, hover tooltips. Only `cost_vs_qa` and
  `time_vs_qa`: QA score against `cost_usd` and builder minutes. One color per technology,
  labels in that color placed without overlaps (leader line when moved), axes zoomed to
  the data (`charts.nice_range`).

### 9.4 `spread`: repeated runs

`spread <series | run_id...>` combines two or more finalized runs into `runs/<series>/spread.json` and
`spread.md` (`runs/<last run>-spread/` for runs without a common series): per metric and technology
the number of runs, median, lowest and highest value, and `close`, the technologies whose range reaches
that of the best median and which the runs therefore do not separate from it. It refuses runs that
differ in `SPEC.md`, model alias or effort, and warns about different exact models, different
harness fingerprints and fewer than three runs.

## 10. Commands

```bash
python3 -m agentic_bench init --spec <spec> --tech <tech>... [--model M] [--effort E] [--run-id ID] [--repeat N]
python3 -m agentic_bench record-build <run_id> <tech> [--status S] [--tokens N --tool-uses N --duration-ms N] [--model-id ID]
python3 -m agentic_bench qa-prepare <run_id> [--model M] [--effort E] [--tech <tech>...] [--refresh-harness]
python3 -m agentic_bench qa-harness <run_id> [--tech <tech>...] [--refresh-harness]   # open interface only (§7.1)
python3 -m agentic_bench qa-record <run_id> <tech> [--status S] [--tokens N --tool-uses N --duration-ms N] [--model-id ID]
python3 -m agentic_bench remeasure <run_id>
python3 -m agentic_bench finalize <run_id>
python3 -m agentic_bench spread <series | run_id...>
python3 -m agentic_bench status <run_id> | list | doctor
```

Every command prints one JSON object; `{"error": ...}` with exit code 2 means stop.
`--status` ∈ `completed | failed | stopped | max_turns`.

## 11. Testing

`make test` runs everything with simulated subagents and costs nothing: the metric
comparison, charts and report, scorecard rules, the harness runner, the guard hook, both spec harnesses against
reference and planted-bug fixtures, and an end-to-end CLI run.
