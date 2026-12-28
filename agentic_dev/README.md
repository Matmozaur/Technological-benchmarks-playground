# agentic_dev — benchmarking technologies for agentic development

> Which technology lets an AI agent deliver correct, robust, well-designed
> software **on its own, in one shot**, and at what cost?

This benchmark is a **Claude Code workflow**: two slash commands in a Claude Code
session in this repository.

```
/bench-run log-analyzer python go rust                   # build: one isolated subagent per technology (sonnet)
/bench-qa  20261226-101500-log-analyzer                  # grade: separately, with another model (opus)
/bench-results 20261226-101500-log-analyzer              # how they compare, and why (free)
```

Or all three in one go: `/bench-full log-analyzer python go rust`.

1. **Build.** `/bench-run` starts one `bench-builder` subagent per technology, in
   parallel. Each gets the same brief and works alone in its own workspace. Nobody
   answers its questions, and it cannot see the other builds. It may extend its
   own tooling while it works, with skills, packages and helper subagents.
2. **QA.** `/bench-qa` rebuilds every delivery from a clean copy and runs the spec's
   shared acceptance suite and stress workload on it. This part uses no model
   (one exception: [open-interface specs](#how-it-works)). Then one `bench-qa-evaluator` per technology attacks the
   program with invalid input, weird behaviour and stress, reviews the code, and
   writes a 0–10 scorecard with evidence.
3. **Report.** `finalize` puts every measurement and every QA score side by side,
   compares each metric on its own, adds one weighted QA score, and writes
   `report.html` with charts. There is no overall ranking.

```
/bench-run ─► init ─► bench-builder × N ─► record-build
/bench-qa  ─► qa-prepare (clean rebuild + shared suites) ─► bench-qa-evaluator × N ─► qa-record ─► finalize
```

The orchestrating session never builds or grades anything itself. Everything that
is measured rather than judged is done by a small stdlib helper,
`python3 -m agentic_bench`, which never calls a model. Its jobs: workspaces, briefs,
delivery checks, harness runs and the report. Contracts:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## How it works

**The question.** Give the same model the same task and change only the technology.
What changes in the result, and in the effort it took? The benchmark rates the pair
*technology + model*, not the language itself: a good result can come from the
language, its tooling, or how well the model knows it. For choosing a stack for
agents, that pair is what matters.

**The experiment.** One run = one spec × N technologies × one build each.

| | |
| --- | --- |
| Varied | the technology: its label, a short hint and its toolchain |
| Held constant | spec, brief, builder model and effort, turn limit, toolkit, hidden tests, stress workload, QA model and rubric |
| Measured by code | clean rebuild, hidden acceptance tests, stress workload, program size, builder usage |
| Judged by a model | correctness beyond the tests, robustness, performance at other sizes, design |

**Who does what.** Four parties, so that nobody grades their own work:

| Party | Does | Never does |
| --- | --- | --- |
| Your Claude Code session | starts subagents, passes prompts verbatim, records usage | builds, fixes or grades |
| `bench-builder` (one per technology) | turns `SPEC.md` into a working delivery, alone | sees the hidden tests, the rubric anchors or other builds |
| `agentic_bench` helper (plain Python) | rebuilds, tests, measures, compares, writes the report | calls a model |
| `bench-qa-evaluator` (one per technology) | attacks the program, reviews the code, scores it | changes the build or sees other technologies |

**Why it is built this way.**

| Choice | Reason |
| --- | --- |
| One shot, nobody answers | measures autonomy; human help would differ per build |
| Hidden black-box tests, run through `scripts/run.sh` | the same tests fit every language, and builders cannot code to them |
| Rebuild from a clean copy | "works on the builder's machine" does not count |
| Build and QA are separate, ideally with different models | less self-preference bias |
| Tests and measurements first, judgement second | the evaluator adds what tests miss and must cite evidence |
| No overall ranking | the right trade-off between quality, cost and speed depends on you |

**Open-interface specs** (`log-analyzer`, `meeting-rooms`, `team-chess`) let the builder design the API, so the
shared tests cannot know it. Each evaluator first writes a small adapter that
translates the tests' calls into that API; then the helper runs the same tests
through it. Here a model does influence the measurement: a bad adapter can fail a
good build. The adapter is stored with the results so you can check it.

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

> **The image is behind the technology profiles.** It has Python 3.12, Java 21 and
> Node.js 22 and no PHP, while the profiles promise Python 3.14, Java 25, Node.js 26
> (`javascript`, `typescript`) and PHP 8.5. Until the Dockerfile is updated, run
> `python3 -m agentic_bench doctor` inside the image, compare the versions it prints with
> the profile labels (it does not flag an older version itself), and use the image only
> for technologies that match.

## Running

Every run costs real money, because each builder and evaluator is a full Claude
session. Try the tiny spec first:

```
/bench-run smoke-wordfreq python go model=haiku
/bench-qa <run_id> model=sonnet
```

* `/bench-run <spec> <tech>... [model=…] [effort=…] [repeat=N]` confirms, creates the run, starts the
  builders (at most `build.max_parallel` at once) and records each one's tokens,
  tool uses and duration as it finishes. `repeat=3` does it all three times, for three times the money.
* `/bench-qa <run_id> [model=…] [effort=…] [tech …]` prepares and starts the evaluators (at
  most `qa.max_parallel` at once, by default 4; their own stress tests then share the machine, while the shared harness still measures one build at a time), records their scorecards (one repair round if a card is
  invalid), then writes the report.
* `/bench-full <spec> [<tech>...] [model=…] [effort=…] [qa_model=…] [qa_effort=…] [repeat=N]` runs both, one after the
  other, and then explains the report. It confirms once. Without technologies it takes those of the newest run;
  `/bench-full <run_id>` continues an interrupted run.
* `python3 -m agentic_bench spread <series>` (free) combines repeated runs: median, range, and which
  technologies are not separated from the best.
* `/bench-results [<run_id> …]` explains and compares results.
* `/bench-new-spec` authors a new spec with its harness.

Defaults (`config.toml`): builders run on `sonnet`, evaluators on `opus`, both at
effort `medium` (`low | medium | high | xhigh | max`). Every subagent ends its reply
with `MODEL_ID: <id>`, the exact model it ran on (e.g. `claude-sonnet-5-6`); the
report header shows the alias, the exact IDs and the effort of both roles
(an ID the agent didn't report stays `null`).

## Inputs

| Spec | What it stresses |
| --- | --- |
| `smoke-wordfreq` | Tiny word counter: validates the pipeline cheaply |
| `log-analyzer` | A command-line tool from a short ticket: the builder designs the command line and the output (graded by QA, reached through an adapter) and works out the implied parsing rules; broken lines, aggregation, percentiles, JSON, error handling, 1M-line inputs with bounded memory |
| `meeting-rooms` | The hard HTTP backend, written like a vague ticket: the builder designs the API (graded by QA) and has to work out implied requirements it is never shown; durable bookings that survive `kill -9`, a slow, rate-limited, flaky upstream directory, safe retries, no double booking |
| `team-chess` | A game server with exact rules and an open API: chess for eight players in four teams on a 384-square cross-shaped board. Legal moves for every piece, pieces that pass to the teammate when a king is taken, teams removed from the board, seats that only their owner can play, games that survive `kill -9`, 1,000 games at once |

A spec is `SPEC.md` (what builders get) plus `harness/` (the shared tests, QA
only). Specs are gitignored, so a fresh clone has none: write one with
`/bench-new-spec`. See [specs/README.md](specs/README.md).

Technologies with a profile ([technologies/](technologies/)): `python`,
`typescript`, `javascript`, `go`, `rust`, `java`, `csharp`, `cpp`, `c`, `php`. A profile is a label,
a one-line neutral hint and a `check` command. Any other name works generically
(`zig`). Add a profile by copying one.

A build must deliver `README.md` and `scripts/build.sh`, `test.sh`, `run.sh`. QA
rebuilds from a clean copy, so a build that only works on the builder's machine
gets a 0 % acceptance pass rate.

## The report

`finalize` writes `report.html` (open it in a browser), `report.md` and
`charts/*.svg`. It opens with the task (the spec's title and overview; the HTML
also lists every requirement in a collapsible section). In the HTML, the QA score and
each performance metric are bar lists sorted best first, as on the website. Every metric is shown
side by side for all technologies. The one composite is the **QA score**, the
weighted mean of four components (weights in `rubric/rubric.toml`, kept out of the
evaluator's `RUBRIC.md`; a missing one is left out and the others renormalized):

| Component | Weight | Source |
| --- | ---: | --- |
| Correctness | 40% | QA evaluator, 0–10 in 0.1 steps |
| Robustness | 25% | QA evaluator, minus the lag penalty |
| Design & code quality | 20% | QA evaluator |
| Issues | 15% | 10 minus 2.5 per critical, 0.5 per major and 0.1 per minor issue the evaluator found |

Performance is **not** part of the QA score. The only link is the **lag penalty**: a
build whose worst serving or processing metric (throughput, p99 latency, wall time) is
more than 10× worse than the run's best loses 1 robustness point per further factor of
10, at most 1. Performance has its own report section: every measured stress-workload
metric on its own, technologies ranked best first. There is no performance composite.
The evaluator's own performance score is shown but not used. The report prints these
tables with the scores. There is
**no overall ranking**. Every comparison lists the technologies from best to worst
(no bold), and costs and performance also show how many times worse than the best
each technology is (`×1.8`). Every metric comes with a one-line explanation of
what it measures (under its name in the HTML, in "What the metrics mean" in the
Markdown).

| Group | Metrics |
| --- | --- |
| Correctness | delivery contract met, clean rebuild, own tests pass, shared acceptance pass rate |
| Acceptance tests by tag | pass rate per test tag: functional, edge case, invalid input, robustness, … |
| QA evaluation | the weighted QA score; the evaluator's 0–10 scores for correctness, robustness, performance and design; the lag penalty and the robustness minus it; the issues score; issues found by severity |
| Builder agent | cost (API list price), tokens (summed over every request), tool calls, time, lines of code (without installed dependencies), skills/agents it added |
| Performance (own report section) | program size (MB on disk after the clean rebuild: sources, build outputs and installed dependencies, without build caches), then every metric of the spec's stress workload (wall time, memory, start-up, throughput, fixed-rate p99 latency, …) |

HTTP latency is measured only at a **fixed request rate** that is the same for
every build (open loop). Under a back-to-back load a slower server gets fewer
requests and so a shorter queue, and can show a better p99 than a faster one;
that load is used for throughput only.

Charts (light and dark mode, hover for exact values): two scatters, the QA score
against builder cost and against builder time. Every technology has its own color,
its name sits next to its dot in that color (with a leader line when it had to move
away), and both axes are zoomed to the data. The report also has them as a table,
plus the QA score with its components, and every metric ranked best first.

Each technology keeps one color in every chart. QA anchors are in
[rubric/RUBRIC.md](rubric/RUBRIC.md). `python3 -m agentic_bench finalize <run_id>`
regenerates the report for free. `remeasure <run_id>` first reads tokens, cost and lines
of code again from the transcripts and workspaces, as long as those still exist.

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
| `runs/<id>/builds/<tech>/build.json` | Delivery check, tokens and cost, tool calls, time, LOC, self-added tooling |
| `runs/<id>/qa/<tech>/` | `harness_results/`, `scorecard.json`, `QA_REPORT.md`, `evidence/`, `qa.json` |
| `runs/<id>/results.json` | Every metric per technology, with best values and ratios |
| `runs/<id>/report.html`, `report.md`, `charts/` | The report with charts |
| `work/<id>/` | Agent workspaces, QA copies, briefs |

Both trees are gitignored. To show a finalized run on the public website, see
[../website/README.md](../website/README.md).

## How far to trust the results

The design is sound for its question: one variable, hidden tests, clean rebuilds,
separate grading. The results so far support **"can this model build this in
technology X, and what goes wrong?"** They do **not** support "X is better than Y",
except for very large gaps. Reviewed on 2026-12-27 against the 16 builds recorded by then:

| Metric | Trust | Why |
| --- | --- | --- |
| Clean rebuild, acceptance tests | high, but little contrast | objective, but 13 of the 16 builds passed everything and the other three failed the same single test: the specs are too easy to separate technologies |
| QA issues and evidence | good | concrete and reproducible; the most useful output |
| QA scores | low for small gaps | one evaluator, one pass, no calibration between technologies. The first 8 cards span only 8.5-9.5 for performance and design; robustness spreads most (7-9.5) |
| Memory, program size | good for large gaps | runtimes outside the delivery (Python, .NET, JVM) are not in the size |
| Throughput | good for clear gaps; in older runs only for slow builds | the older load client was the limit, see below |
| Builder time | rough | parallel builders share one machine and the API's speed varies |
| Builder cost, tokens | good | summed over every request in the transcript; the cost is the API list price, not what a subscription costs you |

### Known problems

Most important first.

1. **One run is one sample.** Agents are stochastic, so a gap may be luck.
   `/bench-run … repeat=3` builds everything three times, and `spread` shows the median and
   range and which gaps survive. No published result has been repeated yet, because every
   repeat costs a full run.
2. **Older runs keep their old measurements.** Runs whose `results.json` has no
   `harness_sha256` were measured with an earlier harness: throughput capped by the load
   client at about 4,000 requests/s, start-up time in steps of 0.1 s, `vendor/` already
   installed in the rebuilt PHP copy, and evaluators stress-testing three at a time. Don't
   compare their performance numbers with those of newer runs.
3. **The information barrier is best effort.** The guard checks every tool call and resolves
   relative paths, but not paths that a script computes.
4. **The load client shares the machine with the program under test**, and disk writes go to
   the same disk. That is the same for every build, but the numbers are not those of a dedicated server.

### Always keep in mind

* **Small, new projects only.** Nothing here tests changing a large existing codebase.
* **Results age.** They hold for the exact model IDs in the report.
* **Ratios compare within a run**; compare absolute values only across runs of the
  same spec text, on the same machine.
* **A refreshed harness** (`--refresh-harness`) was changed after the builds existed.
  Every build gets the same new tests, and `run.json` records it.
* **The builder cost uses list prices** from `[prices]` in `config.toml`. Update them when
  prices change; the QA side has no cost figure.

## Development

```bash
make test        # helper, hooks, both spec harnesses, end-to-end CLI run (free, ~2 min)
```

Read [CLAUDE.md](CLAUDE.md) before changing anything here.
