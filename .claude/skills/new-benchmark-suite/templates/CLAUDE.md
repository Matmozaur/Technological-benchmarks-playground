# {{SUITE}}: guidance for Claude

{{DESCRIPTION}} See [README.md](README.md) for the tasks and the user-facing docs.

## Layout

| Path | Role |
| ---- | ---- |
| `<subject>/` | One implementation per technology. Each one handles every task |
| `bench/run_benchmarks.py` | Runner: `SUBJECTS` (command per subject), `DEFAULTS` + `build_tasks()`, hyperfine, `summary.json`, `--check` |
| `bench/plot.py` | Chart per task |
| `config.toml` | Sizes, hyperfine runs/warmup/time limit, subject toggles (mounted, so no rebuild is needed) |
| `.env` | Container limits (`CPUS`, `CPUSET`, `MEMORY`, `MEMRESERVATION`) |
| `Dockerfile`, `docker-compose.yml`, `Makefile` | The build commands in the Dockerfile and the Makefile local targets must match |
| `results/`, `bin/` | Generated and gitignored. Never edit or commit them; re-run the runner |

## Invariants

1. Every subject has the same interface (`<program> <task> <args...>`), the same
   workload and the same deterministic inputs.
2. Every subject prints the same checksum, and that checksum depends on all of
   the work. Run `make check` (or `make local-check`) after any change.
3. Use release/optimised builds everywhere. Don't tune flags for a single subject.
4. A change to the workload goes into every subject in the same commit.

## Run

`make build && make check && make bench` (Docker), or `make local-build local-check local-run`.
