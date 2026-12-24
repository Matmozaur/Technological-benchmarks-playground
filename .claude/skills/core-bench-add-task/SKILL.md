---
name: core-bench-add-task
description: Checklist for adding a new benchmark task (for example hashmap, sort, json_parse, fib_recursive, nbody, alloc) to the core_language suite across all seven languages. Covers the shared algorithm spec, each implementation (C, C++, Rust, Go, Java, Python, Mojo), the checksum output, DEFAULTS and build_tasks in bench/run_benchmarks.py, the config.toml section, the Makefile target and .PHONY, the README task table, verify_checksums.py cases, and a fairness review. Use when the user wants a new workload or task in core_language.
argument-hint: "<task-name> [short description]"
---

# Add a task to core_language

Task: `$ARGUMENTS`. Use a lowercase snake_case id, `<task>`; it is used verbatim on the CLI,
in Make, in config and in results. An optimised variant of an existing task is named
`<base>_opt`. Read `core_language/CLAUDE.md` first.

## 1. Specify before coding

Write down, and later put in the README, exactly:

- **CLI**: `<program> <task> <n> [m]`, with the meaning of `n` and `m` (size, threads, ...)
- **Inputs**: generated deterministically from integers inside the program, the way the
  matmul init formulas are. No files, no RNG library (use an LCG with `MUL` if needed),
  no wall-clock seeds.
- **Algorithm**: step by step, with integer widths and wrapping rules (u64 wraps; u32 for
  byte checksums), the float operation order (it changes results), and the thread
  partitioning (`[t*n/T, (t+1)*n/T)`) where threads are involved.
- **Checksum**: a single line on stdout: an unsigned decimal integer, `%.4f` for floats, or
  space-separated integers. It must depend on **all** the work (no dead-code elimination),
  so prefer folding every element into it rather than printing one cell.
- **Fairness**: what would let one language cheat (preallocation, library sort versus
  hand-written, SIMD), and the rule that forbids it.

## 2. Implement in every language (same commit)

| Language | File | Add |
| -------- | ---- | --- |
| C | `c/bench.c` | `task_<task>()` + `strcmp` branch in `main` |
| C++ | `cpp/bench.cpp` | function + branch |
| Rust | `rust/src/main.rs` | fn + `match` arm (use `wrapping_*`) |
| Go | `go/main.go` | func + `case` |
| Java | `java/Bench.java` | static method + `case` (print 64-bit with `Long.toUnsignedString`) |
| Python | `python/bench.py` | function + `elif` (mask with `MASK64`/`MASK32`) |
| Mojo | `mojo/bench.mojo` | def + `elif` (sequential fallback if threads are needed; note it) |

Use the same structure, the same loop order and the same constants. If a language cannot do
something (threads in Mojo, real parallelism in CPython), keep the checksum identical and
document the timing caveat.

## 3. Wire it into the harness

- `bench/run_benchmarks.py`:
  - `DEFAULTS["tasks"]["<task>"] = {"enabled": True, "<size_key>": <default>, ...}`
  - `build_tasks()`: append `("<label>", "<task>", "<task>", n, m_or_None)` behind an
    `enabled` check. Several labels may share one task (as `concurrency_small` and
    `concurrency_large` do). Resolve `threads = 0` to `os.cpu_count()` the way `_opt` does.
  - Update the `--task` help string.
- `config.toml`: add a commented `[tasks.<task>]` section with `enabled = true` and sizes that
  take about 0.1–2 s in C. Check that Python stays below `max_time_seconds`, or note it.
- `Makefile`: add `<task>` to the docker task rule (`loop matmul ... <task>:`) and to `.PHONY`.
  Update the usage comment at the top.
- `bench/verify_checksums.py`: add tiny `CASES` (2–3 sizes that hit edge paths: remainders,
  sizes that don't divide the block or thread count, `T > n`) and a branch in `normalise()`
  if the output shape is new. Add a `CROSS_TASK` entry if the new task must equal an
  existing one (as `_opt` must equal its base).
- `README.md`: add a row to the **Tasks** table, a line under **Common CLI**, a
  `make <task>` example, and a **Notes** entry for any optimisation or caveat.
- `bench/plot.py` needs no change: it plots every label.

## 4. Verify

```bash
python3 bench/verify_checksums.py --build --task <task>      # all languages agree?
python3 bench/verify_checksums.py --build                    # nothing else broke
make build && make <task> LANGS="c go"                       # runs under hyperfine
```

The verifier must exit 0. Then hand the diff to the **benchmark-fairness-reviewer** subagent
and fix its critical and major findings.
