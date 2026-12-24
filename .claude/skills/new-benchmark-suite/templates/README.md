# {{SUITE}}

{{DESCRIPTION}}

Every subject (technology) implements the same workload behind the same
interface, and [`hyperfine`](https://github.com/sharkdp/hyperfine) measures
wall-clock time with warmups and repeated runs.

## Subjects

| Subject | Version | Notes |
| ------- | ------- | ----- |
| `python` | CPython 3.12 | example subject, replace it |

## Tasks

| Task  | Description | Size param |
| ----- | ----------- | ---------- |
| `sum` | Sum of squares `0..n` (u64 wrapping), printed as a checksum | `n` |

Every program prints a deterministic checksum, so the work cannot be optimised
away and `make check` can confirm that all subjects agree.

### Common interface

```
<program> <task> <args...>
```

- `sum <n>`

## Configuration

All tunables live in [config.toml](config.toml): task sizes, hyperfine
`runs`/`warmup`, a per-command `max_time_seconds` limit and per-subject toggles.
The file is mounted into the container, so edits take effect on the next run
without a rebuild.

## Run with Docker (recommended)

```bash
cd {{SUITE}}
make build            # build the image (all toolchains + hyperfine)
make check            # all subjects agree on every task's output
make sum              # one task
make bench            # every enabled task
make bench SUBJECTS="python"
make list
```

Results are written to `./results/` (gitignored):

- `summary.json`: mean/stddev/median/min/max per task and subject
- `<task>.json`: raw hyperfine export for each task
- `<task>.png`: log-scale bar chart per task (lower is better)

## Container resources

Limits are set in [.env](.env) and applied by Compose: `CPUS`, `CPUSET` (also
uncomment `cpuset` in docker-compose.yml), `MEMORY` and `MEMRESERVATION`.
Override them per run: `make bench CPUS=2 MEMORY=2g`.

## Run locally (without Docker)

Requires the subjects' toolchains and `hyperfine` on `PATH`.

```bash
make local-build
make local-check
make local-run TASK=sum SUBJECTS="python"
```

## Notes

- **Fairness:** every subject is built with its release/optimised settings,
  using the same commands in the Dockerfile and the Makefile. Runtime
  characteristics (VM startup, GC, interpreters) are part of the result, not
  harness bias.
