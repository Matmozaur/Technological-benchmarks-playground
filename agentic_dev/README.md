# agentic_dev — benchmarking technologies for agentic development

> Which technology lets an AI agent deliver correct, robust, well-designed
> software **on its own, in one shot**, and at what cost?

This benchmark is a **Claude Code workflow**: two slash commands in a Claude Code
session in this repository.

```
/bench-run log-analyzer python go rust model=opus        # build: one isolated subagent per technology
/bench-qa  20261226-101500-log-analyzer model=sonnet     # grade: separately, ideally another model
/bench-results 20261226-101500-log-analyzer              # what won, and why (free)
```

1. **Build.** `/bench-run` starts one `bench-builder` subagent per technology, in
   parallel. Each gets the same brief and works alone in its own workspace. Nobody
   answers its questions, and it cannot see the other builds. It may extend its
   own tooling while it works, with skills, packages and helper subagents.
2. **QA.** `/bench-qa` rebuilds every delivery from a clean copy and runs the spec's
   shared acceptance suite and stress workload on it. This part is deterministic
   and uses no model. Then one `bench-qa-evaluator` per technology attacks the
   program with invalid input, weird behaviour and stress, reviews the code, and
   writes a 0–10 scorecard with evidence.
3. **Score.** `finalize` blends the measurements with the QA judgements into five
   category scores and one weighted overall score, and writes `report.md`.

```
/bench-run ─► init ─► bench-builder × N ─► record-build
/bench-qa  ─► qa-prepare (clean rebuild + shared suites) ─► bench-qa-evaluator × N ─► qa-record ─► finalize
```

The orchestrating session never builds or grades anything itself. Everything that
is measured rather than judged is done by a small stdlib helper,
`python3 -m agentic_bench`, which never calls a model. Its jobs: workspaces, briefs,
delivery checks, harness runs and scoring. Contracts:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Setup

You need Claude Code, Python 3.11+ and git. Docker is recommended.

```bash
cd agentic_dev
make image          # image with every toolchain + Claude Code (once)
make shell          # Claude Code inside the image, repo mounted at /repo (recommended)
make doctor         # environment check, no model
```

`make shell` forwards `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or
`ANTHROPIC_API_KEY`. Inside the image every builder gets the same toolchains and
`sudo`, and nothing reaches your machine outside the repo. Builders run many
commands, so use a permissive mode, e.g. `make shell CLAUDE_ARGS="--permission-mode auto"`.
On your own machine the workflow works too; builders then use your toolchains.

## Running

Every run costs real money, because each builder and evaluator is a full Claude
session. Try the tiny spec first:

```
/bench-run smoke-wordfreq python go model=haiku
/bench-qa <run_id> model=sonnet
```

* `/bench-run <spec> <tech>... [model=…]` confirms, creates the run, starts the
  builders (at most `build.max_parallel` at once) and records each one's tokens,
  tool uses and duration as it finishes.
* `/bench-qa <run_id> [model=…] [tech …]` prepares and starts the evaluators (at
  most `qa.max_parallel`), records their scorecards (one repair round if a card is
  invalid), then scores.
* `/bench-results [<run_id> …]` explains and compares results.
* `/bench-new-spec` authors a new spec with its harness.

## Inputs

| Spec | What it stresses |
| --- | --- |
| `smoke-wordfreq` | Tiny word counter: validates the pipeline cheaply |
| `log-analyzer` | The main benchmark: strict parsing, aggregation, percentiles, exact text/JSON output, error handling, 1M-line inputs |

A spec is `SPEC.md` (what builders get) plus `harness/` (the shared tests, QA
only). See [specs/README.md](specs/README.md).

Technologies with a profile ([technologies/](technologies/)): `python`,
`typescript`, `javascript`, `go`, `rust`, `java`, `cpp`, `c`. A profile is a label,
a one-line neutral hint and a `check` command. Any other name works generically
(`zig`). Add a profile by copying one.

A build must deliver `README.md` and `scripts/build.sh`, `test.sh`, `run.sh`. QA
rebuilds from a clean copy, so a build that only works on the builder's machine
scores 0 for measured correctness.

## Scoring

Five categories, each 0–10 (weights in [rubric/rubric.toml](rubric/rubric.toml),
anchors in [rubric/RUBRIC.md](rubric/RUBRIC.md)):

| Category | Weight | Source |
| --- | ---: | --- |
| Correctness | 35 | 70 % acceptance pass rate after a clean rebuild, 30 % QA |
| Robustness | 20 | QA: invalid, hostile and weird input, failure modes |
| Performance | 15 | 70 % shared stress workload (relative), 30 % QA |
| Design & code quality | 15 | QA: code review |
| Agent cost | 15 | builder tokens relative to the cheapest working build |

Relative metrics give the best technology in the run 10 points. Each doubling
against the best costs 2.5 points. A build that fails its clean rebuild gets at
most 4 points for cost. The overall score is the weighted mean.
`python3 -m agentic_bench finalize <run_id>` rescores a run for free after a rubric change.

## Fairness and isolation

* **Same treatment.** One brief, one toolkit, one model and one turn limit for
  every builder; prompts are passed verbatim.
* **Information barriers.** The guard hook `.claude/hooks/bench_guard.py`
  keeps builders out of the harness, the rubric anchors and other builds. It keeps
  each evaluator to its own technology. It is a barrier against accidents and
  curiosity, not a security boundary.
* **Measured outputs are protected.** Agents work in `work/<run_id>/`. The helper
  copies results into `runs/<run_id>/`, and a project hook blocks hand edits there.

## Outputs

| Path | Contents |
| --- | --- |
| `runs/<id>/run.json`, `spec/` | Run metadata and statuses; frozen spec |
| `runs/<id>/builds/<tech>/build.json` | Delivery check, tokens, tool calls, time, LOC, self-added tooling |
| `runs/<id>/qa/<tech>/` | `harness_results/`, `scorecard.json`, `QA_REPORT.md`, `evidence/`, `qa.json` |
| `runs/<id>/scores.json`, `report.md` | Scores and the readable report |
| `work/<id>/` | Agent workspaces, QA copies, briefs |

Both trees are gitignored.

## Limitations

* **One run is one sample.** Agents are stochastic: repeat runs before trusting
  small differences.
* **QA scores are judgements**, anchored and evidence-backed. A QA model different
  from the builder model reduces self-preference bias.
* **Relative scores compare within a run**; absolute numbers live in `build.json`
  and `perf.json`.
* **Usage** is what Claude Code reports per subagent (tokens, tool uses, duration).
  There is no per-subagent USD figure; check `/cost` or your console.
* **Parallel builders share one machine.** Durations include contention;
  performance numbers come only from the sequential QA harness run.

## Development

```bash
make test        # helper, hooks, both spec harnesses, end-to-end CLI run (free, ~2 min)
```

Read [CLAUDE.md](CLAUDE.md) before changing anything here.
