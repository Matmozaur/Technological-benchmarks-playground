# CLAUDE.md — Technological-benchmarks-playground

This repo compares technologies against each other for a given job. Each
top-level directory is an independent **benchmark suite** with its own runner,
configuration, container and `CLAUDE.md`. Read the suite's `CLAUDE.md` before
working inside it.

| Suite | What it compares | Entry point |
| ----- | ---------------- | ----------- |
| [`core_language/`](core_language/) | Raw compute performance of C, C++, Rust, Go, Java, Python and Mojo on identical tasks (hyperfine) | `cd core_language && make build && make bench` |
| [`agentic_dev/`](agentic_dev/) | How well technologies suit **fully autonomous, one-shot agentic development**: Claude Code builds the same spec in every technology, then a separate QA workflow tests and grades each build 0–10 per category | `cd agentic_dev && make help` |
| `old/` | Legacy REST-API comparison (wrk). Frozen: do not modify or extend | — |

## Golden rules (all suites)

1. **Fairness first.** Every technology gets the same task, inputs, limits and
   measurement. Never tune, simplify or "fix" one technology's variant alone.
   When you change a shared task, change every implementation and re-verify.
   For a second opinion, use the `benchmark-fairness-reviewer` agent.
2. **Results are produced, never edited.** `*/results/**` and `agentic_dev/runs/**`
   are gitignored outputs of the runners. A PreToolUse hook
   (`.claude/hooks/protect_results.py`) blocks hand edits there.
3. **Docker-first.** Suites run in containers with resource limits from config
   (`.env` / `config.toml`) so results are reproducible. Local runs are for
   development.
4. **Config over code.** Sizes, run counts, models, budgets and toggles live in
   each suite's `config.toml` / `.env`. Don't hard-code tunables in runners.
5. **Spending money needs a request.** `agentic_dev` runs call Claude models and
   cost real money. Never start `agentic_bench run` or `agentic_bench qa`
   (or `make run` / `make qa`) unless the user asked for that run. Tests use a
   fake `claude` binary and cost nothing.
6. **Stdlib Python** for tooling (runners, MCP server, hooks, harness library)
   unless a suite already depends on something (matplotlib for charts is optional).

## Claude Code setup in this repo

* **Project skills** (`.claude/skills/`): `core-bench-run`, `core-bench-verify`,
  `core-bench-add-language`, `core-bench-add-task`, `new-benchmark-suite`.
* **Agent** (`.claude/agents/`): `benchmark-fairness-reviewer`, which checks
  implementations and diffs for algorithmic equivalence, flag parity and
  measurement bias.
* **Plugins** (in-repo marketplace `tech-benchmarks`, `.claude-plugin/marketplace.json`):
  * `agentic-bench`: the operator workflow (`/agentic-bench:new-spec`,
    `:run-benchmark`, `:run-qa`, `:analyze-results`, `:add-technology`). It is enabled for
    this project in `.claude/settings.json`.
  * `builder-toolkit` and `qa-toolkit` are loaded **into the benchmark agents**
    by the orchestrator (`--plugin-dir`). They are not meant for interactive use.
  * Local development of the plugins: `/plugin marketplace add ./` or
    `claude --plugin-dir agentic_dev/plugins/<name>`.
* **MCP server** `bench-results` (`.mcp.json` → `tools/bench_mcp/server.py`,
  zero dependencies) exposes read-only access to core_language results and
  agentic_dev runs, scores and scorecards.
* **Hook**: `protect_results.py` (see rule 2).

## Common commands

```bash
# core_language
cd core_language && make build && make loop LANGS="c rust go"
python3 core_language/bench/verify_checksums.py --build      # all languages agree?

# agentic_dev (from agentic_dev/)
make test                                   # orchestrator + harness tests, no model calls
python3 -m agentic_bench doctor             # docker image, credentials, toolchains
python3 -m agentic_bench list | status <run_id>

# repo tooling
python3 -m unittest tools/bench_mcp/test_server.py
claude plugin validate agentic_dev/plugins/<name>
```

## Adding things

* New suite: use the `new-benchmark-suite` skill. Mirror the core_language
  layout: README, CLAUDE.md, config, Dockerfile + compose, Makefile, runner
  writing `results/summary.json`. Then register the suite in the table above and in README.md.
* New language for core_language: use the `core-bench-add-language` skill.
* New technology / spec for agentic_dev: `/agentic-bench:add-technology`,
  `/agentic-bench:new-spec`.

## Conventions

* Commit messages: imperative mood, sentence case ("Add optimized variants for some languages").
* Keep READMEs accurate: when you change behaviour, update the suite README and its CLAUDE.md
  in the same change.
* Don't commit build outputs (`bin/`, `target/`, `__pycache__/`), results, or `.claude/settings.local.json`.
