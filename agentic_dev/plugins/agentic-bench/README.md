# agentic-bench

Operator plugin for people driving the agentic-development benchmark
(`agentic_dev/`) from this repository with Claude Code. It wraps the
`python3 -m agentic_bench` CLI (see `../../docs/ARCHITECTURE.md` §10) in
guided workflows. It is **not** loaded into benchmark agents. The builders
get `builder-toolkit` and QA gets `qa-toolkit`.

## Install

The repository's `.claude/settings.json` declares the `tech-benchmarks`
marketplace (`.claude-plugin/marketplace.json` at the repo root) and enables
this plugin. To install it by hand:

```
/plugin marketplace add Matmozaur/Technological-benchmarks-playground
/plugin install agentic-bench@tech-benchmarks
```

For local development, use `claude --plugin-dir agentic_dev/plugins/agentic-bench`.

## Skills

| Command | What it does | Costs money? |
| ------- | ------------ | ------------ |
| `/agentic-bench:new-spec [description]` | Authors `specs/<name>/` (SPEC.md with `## Interface` + parseable requirement lines, hidden `qa_notes.md`), then lints it (`scripts/lint_spec.py`), validates it with `agentic_bench.spec.load_spec` and asks the `spec-reviewer` agent for a review | no |
| `/agentic-bench:add-technology <name>` | Writes `technologies/<id>.toml` (neutral hints, idempotent root `setup`, `check`), verifies it with `doctor`, and explains when to extend the Dockerfile instead | no |
| `/agentic-bench:run-benchmark [spec] [techs]` | Runs doctor, chooses parameters and budget caps (worst case is stated), then launches `agentic_bench run` in the background and monitors it with `status`. Never starts QA | **yes** (builds) |
| `/agentic-bench:run-qa <run_id>` | Runs QA with a chosen (preferably different) model, covering phases plan, harness, evaluate and calibrate, and re-runs with `--force` / `--tech` | **yes** (except `--phase harness`) |
| `/agentic-bench:analyze-results [run_id ...]` | Leaderboards, category drivers per weight profile, cost/quality trade-offs, scorecard findings and cross-run comparisons, through the `bench-results` MCP server or the files. `scripts/drivers.py` decomposes a ranking deterministically | no |

## Agent

`spec-reviewer` is a read-only agent (Read, Grep, Glob) that reviews a spec
for black-box testability, ambiguity, interface completeness, requirement
format, priority balance, technology neutrality and hidden-notes leakage.
It returns a verdict plus fixes that are ready to paste.

## Bundled scripts (stdlib only, read-only)

```bash
cd agentic_dev
python3 plugins/agentic-bench/skills/new-spec/scripts/lint_spec.py specs/<name> [--json]
python3 plugins/agentic-bench/skills/analyze-results/scripts/drivers.py <run_id> [--profile NAME] [--json]
```

## Safety

The skills follow `agentic_dev/CLAUDE.md`:

- Runs are started only on explicit request, after the spec, technologies,
  models and budgets have been confirmed.
- QA is always a separate step.
- `runs/` is never hand-edited (a project hook blocks it).
- Local sandbox mode is only suggested with a clear warning.
