# core_language

Cross-language performance comparison of **C, C++, Rust, Mojo, Go, Java and
Python** on a set of core compute tasks. Every language implements the exact
same algorithms behind an identical command-line interface, and
[`hyperfine`](https://github.com/sharkdp/hyperfine) — the de-facto standard CLI
benchmarking tool — measures wall-clock time with warmups and repeated runs.

## Tasks

| Task              | Description                                                        | Size param |
| ----------------- | ----------------------------------------------------------------- | ---------- |
| `loop`            | Tight LCG accumulation loop (`acc = acc*MUL + i`), single-thread   | iterations |
| `loop_opt`        | Same result, 4-way ILP unroll split across N threads              | iterations |
| `matmul`          | Naive `N x N` dense double-precision matmul (cache-friendly ikj)   | `N`        |
| `matmul_opt`      | Same result, cache-blocked (tiled) + rows split across N threads   | `N`        |
| `concurrency` small | Spawn ~10 threads, each running a compute loop, then join       | threads    |
| `concurrency` large | Spawn ~1000 threads, each running a compute loop, then join     | threads    |
| `string`          | Build a large string by appending, then checksum/scan every char  | operations |

The `_opt` tasks are optimized, multi-threaded variants kept alongside the naive
baselines so you can compare both. All programs print a checksum to stdout so the
compiler can't optimise the work away, and to let you sanity-check that
implementations agree — they do: all seven languages produce identical checksums
(for `_opt` tasks, given the same thread count).

### Common CLI

```
<program> <task> <n> [m]
```

- `loop <iters>` / `loop_opt <iters> <threads>`
- `matmul <N>` / `matmul_opt <N> <threads>`
- `concurrency <threads> <work-per-thread>`
- `string <operations>`

## Configuration

All tunables live in [config.toml](config.toml): task sizes (loop iterations,
matrix dimension, thread counts, string length), hyperfine `runs`/`warmup`, a
per-command `max_time_seconds` limit (a command is killed if it exceeds it), and
per-language on/off toggles. The file is mounted into the container, so edits
take effect on the next run without rebuilding.

The optimized tasks take a `threads` value under `[tasks.loop_opt]` /
`[tasks.matmul_opt]` (`0` = auto = all available CPUs). To scale accurately
under a CPU limit, set `threads` to match `CPUS` (see below), otherwise it
defaults to the host core count.

## Run with Docker (recommended)

Build the image once, then run whichever benchmark you want — you don't have to
run everything at once:

```bash
cd core_language
make build            # build the image (all toolchains + hyperfine + Mojo)

make loop             # run only the loop benchmark (all languages)
make matmul
make loop_opt         # optimized, multi-threaded loop
make matmul_opt       # optimized, multi-threaded matmul
make concurrency      # runs both the small and large thread variants
make string
make bench            # run every task

make loop LANGS="c rust go"   # restrict to specific languages
make list             # show selectable tasks / detected languages
```

Under the hood these call `docker compose run --rm benchmarks --task <name>`.
You can also invoke the runner directly:

```bash
docker compose run --rm benchmarks --task loop matmul --lang c rust go
```

Results are written to `./results/`:

- `summary.json` — aggregated means/min/max per task and language
- `<task>.json` — raw hyperfine export for each task
- `<task>.png` — log-scale bar chart per task (lower is better)

## Container resources (CPU / threads / RAM / GPU)

Resource limits for the benchmark container are set in [.env](.env) and applied
by Compose:

| Variable         | Meaning                                                        | Default |
| ---------------- | -------------------------------------------------------------- | ------- |
| `CPUS`           | CPU-time quota (≈ number of cores the container may use)       | `4`     |
| `CPUSET`         | Pin to specific hardware threads, e.g. `0-3` (see below)       | unset   |
| `MEMORY`         | Hard RAM limit                                                 | `4g`    |
| `MEMRESERVATION` | Soft RAM reservation                                           | `512m`  |
| `GPU_COUNT`      | GPUs to expose with the GPU override (number or `all`)         | `all`   |

Override per run without editing the file:

```bash
make matmul CPUS=2 MEMORY=2g
docker compose run --rm -e CPUS=8 benchmarks --task loop
```

`CPUS` throttles CPU *time* but the container still sees every host core
(`nproc`). To restrict the number of visible hardware threads (so `nproc`,
`GOMAXPROCS`, thread pools, etc. shrink too), uncomment `cpuset` in
[docker-compose.yml](docker-compose.yml) and set `CPUSET` in `.env`.

**GPU:** add `GPU=1` to any target (or compose in `docker-compose.gpu.yml`
manually) to grant NVIDIA GPU access — requires the NVIDIA Container Toolkit:

```bash
make loop GPU=1
docker compose -f docker-compose.yml -f docker-compose.gpu.yml run --rm benchmarks --task loop
```

The current tasks are CPU-only; the GPU plumbing is provided for future GPU
workloads (e.g. Mojo GPU kernels).

## Run locally (without Docker)

Requires the toolchains on your `PATH`: `gcc`, `g++`, `cargo`, `go`,
`javac`/`java`, `python3`, `hyperfine`, and `mojo` (`pip install mojo`).

```bash
cd core_language
make local-build                      # compile all artifacts into ./bin
make local-run                        # run all tasks
make local-run TASK=loop LANGS="c rust"   # narrow tasks/languages
```

## Notes

- **Fairness:** AOT languages (C/C++/Rust/Go) are compiled with `-O3`/release
  profiles. Java pays JVM startup + JIT warmup each process invocation; Python
  runs on CPython. These are inherent runtime characteristics, not harness bias.
- **Concurrency model differs by design:** Go uses goroutines (M:N), C/C++/Rust/
  Java use OS threads, and CPython threads are serialised by the GIL for
  CPU-bound work — the small vs large thread comparison is meant to surface
  exactly these differences.
- **Mojo** is installed from PyPI (`pip install mojo`, Mojo 1.0) into an isolated
  venv and compiled with `mojo build`. Its 1.0 stdlib does not expose a portable
  threading/`parallelize` primitive, so the concurrency task and the `_opt` tasks
  run sequentially in Mojo (same checksums, single-threaded timing) — see the
  note in [mojo/bench.mojo](mojo/bench.mojo). If the Mojo toolchain is
  unavailable the runner skips it automatically; any subset of present languages
  is benchmarked.
- **Optimized tasks:** `loop_opt` uses 4 independent accumulators (instruction-
  level parallelism) split across OS threads; `matmul_opt` uses cache blocking
  (tiling) with rows partitioned across threads. They produce the exact same
  results as the naive versions (`matmul_opt` is even bit-identical since the
  float accumulation order is preserved). CPython's `_opt` tasks are GIL-bound so
  they don't actually parallelise — an intentional, honest result.
- Because runtimes span several orders of magnitude, charts use a log scale.
