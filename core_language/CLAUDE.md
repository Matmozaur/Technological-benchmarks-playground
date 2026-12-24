# core_language — guidance for Claude

Cross-language performance suite: C, C++, Rust, Go, Java, Python and Mojo implement
the **same algorithms** behind the **same CLI**. `hyperfine` times them. Read
[README.md](README.md) for the task list and the user-facing docs.

## Layout

| Path | Role |
| ---- | ---- |
| `c/bench.c`, `cpp/bench.cpp`, `rust/src/main.rs`, `go/main.go`, `java/Bench.java`, `python/bench.py`, `mojo/bench.mojo` | One implementation per language. Each file holds every task |
| `bench/run_benchmarks.py` | Runner: `LANGUAGES` (command per language), `DEFAULTS` + `build_tasks()` (task → argv), hyperfine, `summary.json` |
| `bench/plot.py` | Log-scale bar chart per task |
| `bench/verify_checksums.py` | Correctness gate: all languages, tiny sizes, checksums must agree |
| `config.toml` | Task sizes, thread counts, hyperfine runs/warmup/`max_time_seconds`, per-language toggles. Mounted into the container, so no rebuild is needed |
| `.env` | Container limits: `CPUS`, `CPUSET`, `MEMORY`, `MEMRESERVATION`, `GPU_COUNT` |
| `Dockerfile`, `docker-compose.yml`, `docker-compose.gpu.yml` | Image with all toolchains. Compile steps mirror the Makefile local targets |
| `Makefile` | Docker targets (`build`, `bench`, `<task>`, `list`, `shell`) and local targets (`local-build`, `local-run`, one per language) |
| `results/`, `bin/`, `rust/target/` | Generated and gitignored. Never edit or commit them |

## Hard invariants (do not break)

1. **Same CLI everywhere:** `<program> <task> <n> [m]`. The tasks are `loop <iters>`,
   `loop_opt <iters> <threads>`, `matmul <N>`, `matmul_opt <N> <threads>`,
   `concurrency <threads> <work>` and `string <ops>`.
2. **Same algorithm, inputs and constants:** `MUL = 6364136223846793005`,
   `MMBLOCK = 64`, the matrix init formulas, the thread partitioning
   (`lo = t*n/T`) and the 4-accumulator ILP unroll. If you change one language,
   change all of them in the same commit.
3. **Same checksums.** Every program prints a checksum, which stops the compiler
   from deleting the work and proves the languages agree. Integers wrap at 64 bits
   (the string checksum at 32 bits). matmul prints `%.4f`. `matmul_opt(N,T)` must
   equal `matmul(N)`, and `loop_opt` depends on `T`. Run
   `python3 bench/verify_checksums.py --build` after any change to an
   implementation.
4. **No dead-code elimination:** every computed result must flow into the printed
   checksum. Do not add work whose result is never printed.
5. **Fair builds:** AOT languages use `-O3` / release profiles (`rust/Cargo.toml`
   has lto + codegen-units=1). Do not tune flags, add `-march=native`, or turn
   on fast-math for one language only. A flag change goes into both the
   `Dockerfile` and the `Makefile`.
6. **Honest runtime characteristics:** JVM startup/JIT, the CPython GIL and Mojo
   1.0 running `_opt`/concurrency sequentially are intended results. Do not hide
   them with per-language workarounds. Concurrency models differ by design
   (goroutines versus OS threads).
7. **`_opt` thread counts:** set by `[tasks.*_opt] threads` in `config.toml`
   (`0` means all CPUs). Keep it equal to `CPUS` from `.env` so scaling numbers mean
   something.

## Build and run

Docker comes first (all toolchains, reproducible):

```bash
make build                         # image
make loop | matmul | loop_opt | matmul_opt | concurrency | string
make bench                         # all tasks
make matmul LANGS="c rust go" CPUS=2 MEMORY=2g
make loop GPU=1                    # NVIDIA passthrough (tasks are CPU-only today)
make list                          # tasks and detected languages
```

Local runs (host toolchains: gcc, g++, cargo, go, javac, mojo, python3, hyperfine):

```bash
make local-build                   # into ./bin
make local-run TASK=loop LANGS="c rust"
python3 bench/verify_checksums.py --build   # fast correctness check, no hyperfine needed
```

Missing toolchains or artifacts are skipped automatically, by both the runner and
the verifier.

Results go to `results/` (`summary.json`, `<task>.json` raw hyperfine output,
`<task>.png`). A hook blocks hand edits there; re-run the benchmark instead. The
`bench-results` MCP tool `core_language_results` summarises `summary.json`.

## Checklists (skills)

- Run or summarise benchmarks: `/core-bench-run`
- Add a language: `/core-bench-add-language <name>`
- Add a task: `/core-bench-add-task <name>`
- Verify checksums and interpret failures: `/core-bench-verify`
- Review a change for fairness: delegate to the `benchmark-fairness-reviewer` subagent

## Don'ts

- Don't commit `results/`, `bin/`, `rust/target/` or `*.class`.
- Don't change one language's algorithm, output format or CLI without changing
  all the others.
- Don't change benchmark sizes in the implementations. Sizes live in
  `config.toml` (and `DEFAULTS` in `run_benchmarks.py`).
- Don't add I/O, allocation or startup work inside the timed program unless every
  language does the same.
- Don't report a speed-up without re-running `verify_checksums.py` and the
  affected benchmark under the same `.env` limits.
- Don't touch `../old/` (legacy).
