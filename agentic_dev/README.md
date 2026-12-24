# agentic_dev — benchmarking technologies for agentic development

> Which technology lets an AI agent deliver complete, correct, robust,
> maintainable software **on its own, in one shot**, and at what cost?

You give the benchmark **one requirements spec** and **a list of technologies**
(programming languages, for a start). It then:

1. **Builds:** one isolated, fully automatic Claude Code session per technology
   implements the spec from scratch. No human is in the loop, and no builder sees
   another build. Before building, each builder can **extend its own tooling**
   with project skills, subagents, MCP servers, plugins and system packages.
2. **Runs QA:** a separate workflow you start yourself, usually with a
   **different model**. It writes one technology-agnostic black-box harness from
   the spec, without looking at any implementation, and runs it identically
   against every build. Then a QA agent per technology does the following:
   * triages harness failures;
   * attacks the build with invalid input, weird behaviour and stress tests;
   * reviews the code, the design and the delivered tests;
   * tries a realistic **change request** to measure extensibility.

   Each QA agent writes a **0–10 scorecard with evidence**. A final calibration
   pass compares all scorecards side by side for consistent strictness.
3. **Scores:** objective metrics (token cost, agent efficiency, acceptance pass
   rate, performance numbers) are blended with the QA judgements into 13 category
   scores and several weighted overall scores, rendered as a Markdown report with
   charts.

```
SPEC.md + techs ──► build (parallel, isolated, one-shot) ──► builds/<tech>/
qa (separate, other model) ──► A. harness from spec only
                             ├► B0. deterministic harness run per tech
                             ├► B. QA lead + subagents per tech ──► scorecard.json
                             └► C. calibration across techs
score ──► scores.json   report ──► report/report.md
```

The contracts between all the parts are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

```bash
cd agentic_dev
make image                       # polyglot sandbox image with Claude Code (once, ~GBs)
export CLAUDE_CODE_OAUTH_TOKEN=… # from `claude setup-token` (subscription), or ANTHROPIC_API_KEY=…
make doctor                      # docker, image, credentials, toolchains

# 1. Build: one spec, several technologies, builder model of your choice
python3 -m agentic_bench run --spec log-analyzer --tech python typescript go rust java --model opus

# 2. QA: started separately, typically with another model
python3 -m agentic_bench qa <run_id> --model sonnet

# 3. Read the results
python3 -m agentic_bench status <run_id>
open runs/<run_id>/report/report.md
```

For a cheap first try of the whole pipeline, run `make smoke MODEL=haiku` on the
tiny `smoke-wordfreq` spec. The `make test` suite runs the complete pipeline
against a fake `claude` binary at zero cost.

Using Claude Code interactively in this repo, the **`agentic-bench` plugin**
(enabled in `.claude/settings.json`) drives all of this:
`/agentic-bench:new-spec`, `/agentic-bench:run-benchmark`,
`/agentic-bench:run-qa`, `/agentic-bench:analyze-results`, `/agentic-bench:add-technology`.
The `bench-results` MCP server lets Claude query runs, scores and scorecards.

## Inputs

### Specs ([specs/](specs/))

| Spec | Kind | What it stresses |
| ---- | ---- | ---------------- |
| `smoke-wordfreq` | cli | Tiny word counter, used to validate the pipeline cheaply. Ships its own harness |
| `log-analyzer` | cli | Streaming parsing, aggregation, filters, gzip, large inputs, exact output formats |
| `url-shortener` | http | REST API design, validation, persistence, concurrency, status-code discipline |
| `kv-store` | http | Concurrency correctness, TTLs, CAS, snapshots on SIGTERM, stress |

A spec directory holds:

* `SPEC.md`, with requirement lines like `- **FR-1** (MUST) …` and an
  `## Interface` section.
* An optional hidden `qa_notes.md`, with edge cases, stress parameters and the
  change request.
* Optional `assets/`.
* An optional `harness/`, which lets QA skip planning.

See [specs/README.md](specs/README.md) for how to write one, or use `/agentic-bench:new-spec`.

### Technologies ([technologies/](technologies/))

`python`, `typescript`, `javascript`, `go`, `rust`, `java`, `kotlin`, `csharp`,
`cpp`, `c`. Each profile is a small TOML file with a label, short neutral hints,
an optional `setup` (installs toolchains the image lacks) and a `check` command.
Any other technology string works too, generically (`--tech zig`). The hints are
deliberately minimal and symmetric, so the benchmark measures the technology and
not the prompt.

## What a build must deliver

Every builder must leave the same **delivery contract**, so QA can treat all
technologies identically:

* `delivery.json`
* `README.md`
* `DELIVERY.md`, with per-requirement status and evidence
* `scripts/{setup,build,test,run}.sh`

QA rebuilds every delivery **from scratch in a fresh container**, so reproducible
builds are part of the grade. The `builder-toolkit` Stop hook stops a builder
from finishing while the contract is unmet.

## Scoring

13 categories, each 0–10 (details and anchors in [rubric/RUBRIC.md](rubric/RUBRIC.md),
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
| Token cost | objective: builder spend, relative to the cheapest technology |
| Agentic development efficiency | objective: wall clock, turns, tool-error rate |

Relative metrics give the best technology in the run a 10. Each doubling
relative to the best costs 2.5 points. Overall scores are weighted means under
several **profiles**:

* `agentic_fit` is the default.
* `production_quality` ignores cost.
* `cost_sensitive` weights cost and agent efficiency heavily.
* `performance_critical` weights speed and footprint heavily.

## Sandboxing, auth and cost control

* **docker** (default): each build and each QA evaluation gets its own container
  from `agentic-bench:latest` (non-root user `agent` with sudo, network on, CPU
  and memory limits from `config.toml`). Agents run with bypassed permission
  checks *inside* the container. A container limits what an agent can reach,
  but it is not a hard security boundary.
* **local**: everything runs on your machine. Agent working directories live
  under `~/.cache/agentic-bench/work`, so this repo's `CLAUDE.md` files never
  leak into the agents. Local mode is refused unless you set
  `--set sandbox.local_allow_bypass=true`.
* **Auth**: the host's `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` (and
  Bedrock/Vertex variables) are forwarded into the containers. If both are set,
  the API key wins.
* **Isolation from your setup**: every session runs with `--strict-mcp-config`,
  so your personal MCP servers stay out. Local mode also uses
  `--setting-sources project,local`, so your user settings and plugins stay out
  as well.
* **Limits**: every session has `--max-turns`, `--max-budget-usd` and a
  wall-clock timeout, configured per phase in [config.toml](config.toml).
  Override any value with `--set`, for example
  `--set build.build.max_budget_usd=10 --set qa.max_parallel=2`.

## Outputs (`runs/<run_id>/`, gitignored)

| Path | Contents |
| ---- | -------- |
| `run.json` | Run metadata and statuses |
| `spec/` | Frozen copy of the spec |
| `builds/<tech>/` | `workspace/`, `build.json` (cost, tokens, turns, tool calls, LOC, extensions), transcripts |
| `qa/plan/` | The shared harness, `TEST_PLAN.md`, `CHANGE_REQUEST.md` |
| `qa/<tech>/` | `harness_results/`, `scorecard.json`, `QA_REPORT.md`, `evidence/`, `probe_diff.json` |
| `qa/calibration/` | `calibration.json` |
| `scores.json` | Final scores (`scores.preliminary.json` holds the scores before calibration) |
| `report/` | `report.md`, `report.json` and charts |

## CLI

```
python3 -m agentic_bench run    --spec S --tech T1 T2 … [--model M] [--sandbox docker|local] [--parallel N] [--run-id ID]
python3 -m agentic_bench build  <run_id> [--tech …] [--force]
python3 -m agentic_bench qa     <run_id> [--model M] [--tech …] [--phase all|plan|harness|evaluate|calibrate] [--regenerate-harness] [--force]
python3 -m agentic_bench score | report | status <run_id>
python3 -m agentic_bench list | doctor
global: --config PATH, --set section.key=value (repeatable)
```

`make help` lists the Makefile shortcuts.

## Methodology notes and limitations

* **One run is one sample.** LLM agents are stochastic, so repeat runs (or use
  several specs) before drawing conclusions about small score differences.
* **LLM-judged categories** are anchored by the rubric, backed by evidence and
  calibrated across technologies, but they remain judgements. Using a different
  QA model than the builder model reduces self-preference bias.
* **Relative objective scores** compare technologies *within a run*. Compare
  absolute metrics (USD, seconds, MB in `build.json` / `perf.json`) across runs.
* **Fairness:** one prompt, one toolkit, one image and one set of limits for
  every technology. Profiles only add toolchain installation and neutral hints.

## Development

```bash
make test                 # unittest suite: orchestrator, scoring, harness_lib, smoke harness, fake-claude e2e
make validate-plugins     # claude plugin validate on the three plugins
```

Read [CLAUDE.md](CLAUDE.md) before changing anything here.
