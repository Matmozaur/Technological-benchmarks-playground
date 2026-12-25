# agentic_dev — benchmarking technologies for agentic development

> Which technology lets an AI agent deliver complete, correct, robust,
> maintainable software **on its own, in one shot**, and at what cost?

This benchmark is a **Claude Code workflow**. You run it from a Claude Code
session in this repository with two slash commands, and Claude Code does the
work with subagents:

```
/bench-run log-analyzer python typescript go rust model=opus     # build (parallel, isolated, one-shot)
/bench-qa  20261225-101500-log-analyzer model=sonnet             # QA, separately, another model
/bench-results 20261225-101500-log-analyzer                      # what won, and why
```

1. **Build.** `/bench-run` starts one `bench-builder` subagent per technology,
   in parallel. Each builder gets an identical brief, works alone in its own
   workspace and implements the spec from scratch. Nobody answers questions,
   and no builder can see another build. Builders may **extend their own
   tooling** while they work: skills in their workspace, language tools and
   packages, system packages (inside the image) and helper subagents.
2. **QA.** `/bench-qa` is started separately, ideally in a fresh session with a
   **different model**.
   * A `bench-qa-planner` writes one technology-agnostic black-box harness from
     the spec alone, without looking at any implementation.
   * The helper rebuilds every delivery from scratch and runs that harness
     identically against each one (deterministic, no model).
   * One `bench-qa-evaluator` per technology triages the failures, attacks the
     build with invalid input, weird behaviour and stress, reviews code, design
     and tests, and implements a **change request** on a copy to measure
     extensibility. It writes a **0–10 scorecard with evidence**.
   * A `bench-qa-calibrator` compares all scorecards side by side for
     consistent strictness.
3. **Score.** Objective metrics (tokens, agent efficiency, acceptance pass
   rate, performance) are blended with the QA judgements into 13 category
   scores and four weighted overall scores, rendered as a Markdown report.

```
/bench-run ─► helper init ─► bench-builder × N ─► helper record-build ─► runs/<id>/builds/
/bench-qa  ─► A  bench-qa-planner (spec only)        ─► qa/plan/harness/
           ├► B0 helper harness (clean rebuild, shared harness, sequential)
           ├► B  bench-qa-evaluator × N              ─► qa/<tech>/scorecard.json
           ├► C  bench-qa-calibrator                 ─► qa/calibration/calibration.json
           └► helper finalize                        ─► scores.json, report/report.md
```

The orchestrating session never builds or grades anything itself. Everything
that must be identical for every technology, or measured rather than judged
(seeding workspaces, rendering briefs, delivery checks, harness runs, probe
diffs, scoring), is done by a small stdlib helper, `python3 -m agentic_bench`,
which the skills call and which never calls a model. The contracts between all
parts are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Setup

You need Claude Code, Python 3.11+ and git. Docker is strongly recommended.

```bash
cd agentic_dev
make image          # polyglot image: every toolchain + Claude Code (once, ~4.3 GB)
make shell          # Claude Code inside the image, repo mounted at /repo  (recommended)
```

`make shell` forwards `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or
`ANTHROPIC_API_KEY` into the container. Inside it, every builder gets the same
toolchains and `sudo`, and nothing reaches your machine outside the repository.
Builders run many commands, so start Claude Code there in a permissive mode, for
example `make shell CLAUDE_ARGS="--permission-mode auto"`.

You can also run the workflow from Claude Code on your own machine. Builders
then use your installed toolchains, are told not to use sudo, and the harness
rebuilds each delivery in a fresh container when the image exists
(`sandbox.mode = "auto"`).

Check the environment with `make doctor`, which needs no model.

## Running a benchmark

All runs cost real money: every builder and QA agent is a full Claude session.
Try the pipeline on the tiny spec first:

```
/bench-run smoke-wordfreq python go model=haiku
/bench-qa <run_id> model=sonnet
```

* `/bench-run <spec> <tech>... [model=…]` confirms the plan, creates the run,
  starts the builders in the background (at most `build.max_parallel` at a time)
  and records each one as it finishes, including its tokens, tool uses and
  duration.
* `/bench-qa <run_id> [model=…] [tech …] [--regenerate-harness]` runs phases A,
  B0, B and C, then writes `scores.json` and the report. If a scorecard is
  invalid, the workflow sends the errors back to the same evaluator, at most
  twice.
* `/bench-results [<run_id> …]` explains rankings, category scores, weight
  profiles and cost trade-offs, and compares runs (free).
* `/bench-new-spec` and `/bench-add-technology` author new specs and
  technology profiles.

## Inputs

### Specs ([specs/](specs/))

| Spec | Kind | What it stresses |
| ---- | ---- | ---------------- |
| `smoke-wordfreq` | cli | Tiny word counter, used to validate the pipeline cheaply. Ships its own harness |
| `log-analyzer` | cli | Streaming parsing, aggregation, filters, gzip, large inputs, exact output formats |
| `url-shortener` | http | REST API design, validation, persistence, concurrency, status-code discipline |
| `kv-store` | http | Concurrency correctness, TTLs, CAS, snapshots on SIGTERM, stress |

A spec directory holds `SPEC.md` (requirement lines like `- **FR-1** (MUST) …`
and an `## Interface` section), an optional hidden `qa_notes.md` (edge cases,
stress parameters, the change request), optional `assets/` and an optional
`harness/`, which lets QA skip planning. See [specs/README.md](specs/README.md).

### Technologies ([technologies/](technologies/))

`python`, `typescript`, `javascript`, `go`, `rust`, `java`, `kotlin`, `csharp`,
`cpp`, `c`. Each profile is a small TOML file with a label, short neutral hints,
an optional `setup` (installs toolchains in the harness container) and a `check`
command. Any other name works too, generically (`zig`). Hints are deliberately
minimal and symmetric, so the benchmark measures the technology, not the prompt.

## What a build must deliver

`delivery.json`, `README.md`, `DELIVERY.md` (per-requirement status and
evidence) and `scripts/{setup,build,test,run}.sh`. QA rebuilds every delivery
from scratch, so reproducible builds are part of the grade. A stop gate keeps a
builder from finishing while the contract is unmet.

## Scoring

13 categories, each 0–10 (anchors in [rubric/RUBRIC.md](rubric/RUBRIC.md),
weights in [rubric/rubric.toml](rubric/rubric.toml)):

| Category | Source |
| -------- | ------ |
| Requirements completeness | blend: weighted requirement matrix (MUST 3 / SHOULD 2 / MAY 1) + QA |
| Functional correctness | blend: shared acceptance-suite pass rate + QA |
| Robustness & error handling | QA: invalid, hostile and weird input, failure modes |
| Performance & scalability | blend: shared stress workload (relative across techs) + QA |
| Resource efficiency | blend: peak memory, startup and similar (relative) + QA |
| Code quality & idiomatic use | QA |
| Architecture & design | QA |
| Extensibility & maintainability | QA, informed by the change-request probe (difficulty + diff size) |
| Delivered test quality | QA |
| Security & dependency hygiene | QA |
| Build, docs & operability | blend: clean rebuild + delivery contract + QA |
| Token cost | measured: the builder subagent's total tokens, relative to the cheapest |
| Agentic development efficiency | measured: wall clock and tool calls, relative; capped when the build failed |

Relative metrics give the best technology in the run a 10, and each doubling
relative to the best costs 2.5 points. Overall scores are weighted means under
the profiles `agentic_fit` (default), `production_quality` (ignores cost),
`cost_sensitive` and `performance_critical`.

## Isolation and fairness

* **Same treatment.** One brief template, one toolkit, one model and one turn
  limit for every builder. The orchestrator passes prompts verbatim.
* **Information barriers.** An agent-scoped guard hook (`.claude/hooks/bench_guard.py`)
  keeps each builder in its own workspace: other builds, QA material, the spec
  sources and the rubric are refused. The QA planner never sees code, and each
  evaluator sees only its own technology. It is a best-effort barrier against
  accidents and curiosity, not a security boundary.
* **Measured outputs are protected.** Agents work in `work/<run_id>/`. The
  helper copies results into `runs/<run_id>/`, and a project hook blocks hand
  edits there.
* **Your setup stays out.** Inside the image (`make shell`) nothing from your
  `~/.claude` is mounted.

## Outputs

| Path | Contents |
| ---- | -------- |
| `runs/<id>/run.json` | Run metadata, models and statuses |
| `runs/<id>/spec/` | Frozen copy of the spec |
| `runs/<id>/builds/<tech>/build.json` | Status, delivery check, tokens, tool calls, wall clock, LOC, extensions |
| `runs/<id>/qa/plan/` | Shared harness, `TEST_PLAN.md`, `CHANGE_REQUEST.md` |
| `runs/<id>/qa/<tech>/` | `harness_results/`, `scorecard.json`, `QA_REPORT.md`, `evidence/`, `probe_diff.json`, `qa.json` |
| `runs/<id>/qa/calibration/calibration.json` | Calibration adjustments |
| `runs/<id>/scores.json`, `report/` | Final scores, `report.md`, `report.json`, charts |
| `work/<id>/` | The agents' workspaces (build sources, QA copies, briefs) |

Both trees are gitignored.

## Helper commands (free)

```
python3 -m agentic_bench status <run_id> | list | doctor
python3 -m agentic_bench finalize <run_id>      # recompute scores + report, e.g. after a rubric change
```

The step commands the skills use (`init`, `record-build`, `qa-start`,
`plan-done`, `harness`, `eval-prepare`, `eval-done`, `calibrate-prepare`,
`calibrate-done`) are listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §10.

## Methodology notes and limitations

* **One run is one sample.** Agents are stochastic, so repeat runs (or use
  several specs) before drawing conclusions about small score differences.
* **LLM-judged categories** are anchored by the rubric, backed by evidence and
  calibrated, but they remain judgements. A QA model different from the builder
  model reduces self-preference bias.
* **Relative scores compare technologies within a run.** Compare the absolute
  metrics in `build.json` and `perf.json` across runs.
* **Usage numbers** are what Claude Code reports for each subagent (total
  tokens, tool uses, duration). There is no per-subagent USD figure; check
  `/cost` or your console for spend.
* **Parallel builders share one machine.** Build durations include
  contention; performance numbers come only from the sequential harness run.

## Development

```bash
make test        # unittest suite: helper, hooks, harness_lib, smoke harness, scoring (no model calls)
```

Read [CLAUDE.md](CLAUDE.md) before changing anything here.
