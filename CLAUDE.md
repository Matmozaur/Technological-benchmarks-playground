# CLAUDE.md — Technological-benchmarks-playground

This repo compares technologies against each other for a given job. Each
top-level directory is an independent **benchmark suite** with its own runner,
configuration, container and `CLAUDE.md`. Read the suite's `CLAUDE.md` before
working inside it.

| Suite | What it compares | Entry point |
| ----- | ---------------- | ----------- |
| [`core_language/`](core_language/) | Raw compute performance of C, C++, Rust, Go, Java, Python and Mojo on identical tasks (hyperfine) | `cd core_language && make build && make bench` |
| [`agentic_dev/`](agentic_dev/) | How well technologies suit **fully autonomous, one-shot agentic development**: a Claude Code workflow builds the same spec in every technology with isolated subagents, then a separate QA workflow tests every build and reports all metrics side by side plus a weighted QA score (no overall ranking) | `/bench-full <spec> <techs>`, or `/bench-run <spec> <techs>` then `/bench-qa <run_id>` |
| [`website/`](website/) | Not a benchmark: the public site of the agentic_dev runs in `website/published/` (GitHub Pages) | `cd website && make add RUN=<run_id> && make deploy` |
| `old/` | Legacy REST-API comparison (wrk). Frozen: do not modify or extend | — |

Repo-wide architecture overview (diagrams): [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Golden rules (all suites)

1. **Fairness first.** Every technology gets the same task, inputs, limits and
   measurement. Never tune, simplify or "fix" one technology's variant alone.
   When you change a shared task, change every implementation and re-verify.
   For a second opinion, use the `benchmark-fairness-reviewer` agent.
2. **Results are produced, never edited.** `*/results/**` and `agentic_dev/runs/**`
   are gitignored outputs of the runners (for agentic_dev: of the helper,
   `python3 -m agentic_bench`). A PreToolUse hook (`.claude/hooks/protect_results.py`)
   blocks hand edits there. Benchmark agents work in `agentic_dev/work/**`.
   Specs (`agentic_dev/specs/*/`) are local-only too: never commit a spec or a
   result unless the user names it; opt one in with a `!` line in `.gitignore`.
   The same goes for `website/published/`: only runs the user names, added with
   `make add`. Deploying (`make deploy`) publishes them, so do it only when asked.
3. **Docker-first.** Suites run in containers with resource limits from config
   (`.env` / `config.toml`) so results are reproducible. Local runs are for
   development.
4. **Config over code.** Sizes, run counts, models, budgets and toggles live in
   each suite's `config.toml` / `.env`. Don't hard-code tunables in runners.
5. **Spending money needs a request.** `/bench-run`, `/bench-qa` and `/bench-full` (both) start
   Claude subagents and cost real money. Never start them, or their subagents,
   unless the user asked for that run. Tests simulate the subagents and cost
   nothing.
6. **Stdlib Python** for tooling (runners, MCP server, hooks, harness library)
   unless a suite already depends on something (matplotlib for charts is optional).

## Claude Code setup in this repo

* **Project skills** (`.claude/skills/`):
  * core_language: `core-bench-run`, `core-bench-verify`, `core-bench-add-language`,
    `core-bench-add-task`; repo: `new-benchmark-suite`.
  * agentic_dev workflow (on request only): `/bench-run`, `/bench-qa`, `/bench-full` (both, then the report); plus
    `/bench-results`, `/bench-new-spec`.
  * agentic_dev toolkits, preloaded into the benchmark subagents (not for
    interactive use): `bench-builder-*` and `bench-qa-*`.
* **Agents** (`.claude/agents/`): `benchmark-fairness-reviewer` (algorithmic
  equivalence, flag parity, measurement bias); the agentic_dev subagents
  `bench-builder` and `bench-qa-evaluator`, started only by the workflow skills.
* **MCP server** `bench-results` (`.mcp.json` → `tools/bench_mcp/server.py`,
  zero dependencies) exposes read-only access to core_language results and
  agentic_dev runs, scores and scorecards.
* **Hooks**: `protect_results.py` (rule 2, project-wide); `bench_guard.py`
  (agent-scoped, declared in the `bench-*` agents' frontmatter: information barriers).

## Common commands

```bash
# core_language
cd core_language && make build && make loop LANGS="c rust go"
python3 core_language/bench/verify_checksums.py --build      # all languages agree?

# agentic_dev (from agentic_dev/; the benchmark itself runs in Claude Code: /bench-full, or /bench-run and /bench-qa)
make test                                   # helper, hooks, spec harnesses, end to end; no model calls
make shell                                  # Claude Code inside the agentic-bench image
python3 -m agentic_bench doctor             # python, git, toolchains
python3 -m agentic_bench list | status <run_id> | finalize <run_id>

# repo tooling
python3 -m unittest tools/bench_mcp/test_server.py
```

## Adding things

* New suite: use the `new-benchmark-suite` skill. Mirror the core_language
  layout: README, CLAUDE.md, config, Dockerfile + compose, Makefile, runner
  writing `results/summary.json`. Then register the suite in the table above and in README.md.
* New language for core_language: use the `core-bench-add-language` skill.
* New spec for agentic_dev: `/bench-new-spec`; new technology: copy a `agentic_dev/technologies/*.toml`.

## Conventions

* Commit messages: imperative mood, sentence case ("Add optimized variants for some languages").
* Keep READMEs accurate: when you change behaviour, update the suite README and its CLAUDE.md
  in the same change.
* Don't commit build outputs (`bin/`, `target/`, `__pycache__/`), results, or `.claude/settings.local.json`.
