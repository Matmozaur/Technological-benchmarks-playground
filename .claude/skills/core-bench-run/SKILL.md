---
name: core-bench-run
description: Build and run the core_language cross-language benchmarks (C, C++, Rust, Go, Java, Python, Mojo timed with hyperfine). Covers Docker make targets or a local build, task and language selection, CPU/RAM/GPU limits, and summarising results/summary.json as per-task tables with the ratio to the fastest language. Use when the user asks to run, re-run, compare or report language performance or core_language benchmarks, or asks "which language is fastest at X".
argument-hint: "[task...|all] [LANGS=\"c rust go\"] [CPUS=4 MEMORY=4g] [GPU=1] [local]"
allowed-tools: Read, Grep, Glob, Bash(make *), Bash(docker compose *), Bash(docker image *), Bash(python3 *), Bash(nproc), Bash(command -v *)
---

# Run the core_language benchmarks

Arguments: `$ARGUMENTS`. They can name tasks (`loop loop_opt matmul matmul_opt
concurrency string`, or `all`), a language list (`LANGS="c rust go"`), resource
overrides (`CPUS=`, `MEMORY=`, `CPUSET=`), `GPU=1`, and `local` to skip Docker.
With no arguments, run every task and ask nothing. Work from `core_language/`.

## 1. Preflight

1. Read `core_language/config.toml`. Note the sizes, `[hyperfine] runs/warmup/max_time_seconds`,
   the `[tasks.*_opt] threads` values and the `[languages]` toggles (Python is often off).
2. Read `core_language/.env` for `CPUS` and `MEMORY`. If `_opt` `threads` differs from `CPUS`
   (or the `CPUS=` override), tell the user that scaling numbers will be skewed. Don't change it
   silently.
3. Pick the mode. Use **Docker** if `docker compose version` works and the user did not say
   `local`. Otherwise use **local**: check `command -v hyperfine gcc g++ cargo go javac java mojo`
   and list what is missing (missing languages are skipped automatically; hyperfine is required).

## 2. Build

- Docker: `make build`. Re-run it after **any** change to an implementation, the Dockerfile or
  `bench/*.py`, because sources are copied into the image. A `config.toml` change needs no
  rebuild (the file is mounted).
- Local: `make local-build`. A target fails if its toolchain is missing; build only the
  languages you have (`make c cpp rust go`).
- Before a long run, check correctness first:
  `python3 bench/verify_checksums.py --build` (see the `core-bench-verify` skill). Don't publish
  timings for implementations that disagree.

## 3. Run

| Want | Docker | Local |
| ---- | ------ | ----- |
| one task | `make loop` | `make local-run TASK=loop` |
| several tasks | `docker compose run --rm benchmarks --task loop matmul` | `make local-run TASK="loop matmul"` |
| all tasks | `make bench` | `make local-run` |
| subset of languages | append `LANGS="c rust go"` | same |
| resource limits | append `CPUS=2 MEMORY=2g`, or `CPUSET` (also uncomment `cpuset` in docker-compose.yml) | n/a: host resources |
| GPU passthrough | append `GPU=1` (needs the NVIDIA Container Toolkit; today's tasks are CPU-only) | n/a |
| list tasks/languages | `make list` | `python3 bench/run_benchmarks.py --list` |

`concurrency` runs two variants: `concurrency_small` and `concurrency_large`. A full
`make bench` can take many minutes. Use a generous Bash timeout, or run it in the background
and wait for it to finish. Any invocation that exceeds `max_time_seconds` is killed, and hyperfine
records that failure (`--ignore-failure`).

## 4. Results

Written to `core_language/results/` (gitignored; a hook blocks hand edits):

- `summary.json`: mean/stddev/min/max per task and language, **only for the tasks of the last
  invocation**
- `<task>.json`: raw hyperfine export per task (kept from earlier invocations)
- `<task>.png`: log-scale bar chart per task (lower is better)

## 5. Summarise for the user

Prefer the MCP tool `mcp__bench-results__core_language_results` (optional `task`). Otherwise run:

```bash
python3 ${CLAUDE_SKILL_DIR}/summarize.py            # all tasks, merges stale <task>.json files
python3 ${CLAUDE_SKILL_DIR}/summarize.py --task matmul concurrency
```

Report, per task, a table of rank, language, mean (s), ± stddev and **x fastest**
(mean / fastest mean), sorted fastest first. Then add:

- the conditions: task sizes, thread counts, hyperfine runs/warmup, `CPUS`/`MEMORY`, and Docker or
  local mode
- the notable gaps: the largest ratios, `_opt` versus naive speed-up per language
  (`loop_opt` vs `loop`, `matmul_opt` vs `matmul`), and small versus large concurrency
- the inherent caveats, stated as caveats and not as harness bias: Java pays JVM startup and
  JIT warmup per process; CPython is GIL-bound (`_opt` and concurrency do not parallelise);
  Mojo 1.0 runs `_opt` and concurrency sequentially; Go uses goroutines while the others
  use OS threads
- noise: flag any result where stddev is above about 10% of the mean, or where runs < 3
- anything skipped (missing toolchain, disabled in `config.toml`, killed by the time limit)
- stale data: say which tasks came from older `<task>.json` files rather than the latest run

Don't edit anything in `results/`. To change numbers, re-run.
