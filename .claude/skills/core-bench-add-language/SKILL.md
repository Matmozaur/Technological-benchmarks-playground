---
name: core-bench-add-language
description: Complete checklist for adding a new programming language (for example Zig, Nim, C#, Swift, Julia, Kotlin, OCaml) to the core_language benchmark suite. The language must implement every task with identical algorithms, CLI and checksums, and needs a Dockerfile toolchain and compile step, a Makefile local target, the LANGUAGES map in bench/run_benchmarks.py, a config.toml toggle and README updates, then checksum verification and a fairness review. Use when the user wants to add, port or benchmark another language in core_language.
argument-hint: "<language-id> (e.g. zig)"
---

# Add a language to core_language

Language: `$ARGUMENTS`. Call its short lowercase id `<lang>`: it is used in file and binary names
and must match across every step. Work in `core_language/`. Read `CLAUDE.md` there first,
then use `c/bench.c` (the simplest) and `go/main.go` as the reference implementations.

## 1. Implement every task: `<lang>/` directory

Create `<lang>/` with the source (plus any build manifest, such as `Cargo.toml`/`go.mod`).
One program handles every task:

```
<program> <task> <n> [m]       # usage on stderr + exit 1 when argc < 3; "unknown task" -> exit 1
```

| task | args | algorithm (copy it exactly) | stdout |
| ---- | ---- | --------------------------- | ------ |
| `loop` | `n` | `acc=1; for i in 0..n: acc = acc*MUL + i` (u64 wrapping) | `acc` as **unsigned** decimal |
| `loop_opt` | `n T` | T threads (`T<1` -> 1), thread t gets `[t*n/T, (t+1)*n/T)`; 4 accumulators `1,2,3,4` step 4, remainder into `a0`; thread result `a0+a1+a2+a3`; total = wrapping sum | unsigned decimal |
| `matmul` | `N` | `A[i][j]=((i*7+j*13)%100)/10.0`, `B[i][j]=((i*3+j*17)%100)/10.0`, ikj loop, f64; trace of C | `%.4f` |
| `matmul_opt` | `N T` | same init; `T` clamped to `[1, N]`; rows `[t*N/T, (t+1)*N/T)` per thread; tiles of `MMBLOCK=64` in the order ii -> kk -> jj -> i -> k -> j | `%.4f` (must equal `matmul N`) |
| `concurrency` | `T work` | spawn T workers; worker t: `acc=1+t; for i in 0..work: acc=acc*MUL+i`; join; wrapping sum | unsigned decimal |
| `string` | `n` | append `str(i % 100)` for i in 0..n into one string; then for each byte `c`: `checksum = checksum*31 + c` (u32 wrapping), count `'7'` | `"<len> <checksum> <count7>"` |

`MUL = 6364136223846793005`. Rules:

- Use native 64-bit unsigned wrapping arithmetic where the language has it. Otherwise mask
  (Python: `& MASK64`). **Print 64-bit results unsigned.** A signed print (Java `long`) has the
  same bits but different text; use `Long.toUnsignedString`-style formatting.
- Use real OS threads (or the language's idiomatic concurrency primitive) for `loop_opt`,
  `matmul_opt` and `concurrency`. If the language truly lacks threads, run the work sequentially
  with identical checksums and document it (as Mojo does). Never fake the results.
- Every computed value must reach stdout, so the compiler cannot eliminate the work. Print
  nothing else on stdout. Don't add warmup loops, caching or precomputation that other
  languages don't have.
- Write idiomatic but equivalent code. Don't use hand-written SIMD, intrinsics, BLAS or
  libraries for the naive tasks.

## 2. Build: Dockerfile and Makefile (keep them identical)

- `Dockerfile`: install the toolchain (pin a version the way `GO_VERSION` is pinned; prefer
  apt or the official tarball), then add a compile step next to the others, writing
  `/app/bin/<lang>_bench` with **release / -O3-equivalent** optimisation. Don't use
  `-march=native`, fast-math or PGO unless every AOT language gets the same treatment. If the
  toolchain is optional or fragile, use `|| echo "<lang> build skipped"` as Mojo does.
- `Makefile`: add a local target named `<lang>` with the **same** command writing
  `$(BIN)/<lang>_bench`, add it to `local-build:` and `.PHONY`. Recipes that `cd` into a
  subdir use `../$(BIN)`.
- `.gitignore` (in core_language): add any build-output dirs (such as `zig-out/`, `zig-cache/`).

## 3. Register it

- `bench/run_benchmarks.py`, `LANGUAGES`: add `"<lang>": [f"{BIN}/<lang>_bench"]`, or an
  interpreter prefix such as `["java", "-cp", f"{BIN}/java", "Bench"]`. `DEFAULTS["languages"]`
  is derived from this map.
- `bench/verify_checksums.py`, `BUILD_TOOLS`: add `"<lang>": "<compiler on PATH>"` for compiled
  languages, so `--build` knows when to skip.
- `config.toml` `[languages]`: add `<lang> = true`.

## 4. Document it in `README.md`

Intro sentence and language list, the local-run toolchain list, a **Notes** entry for any
runtime characteristic (VM startup, GC, GIL, sequential fallbacks), and the Mojo-style caveat
if threading is missing.

## 5. Verify

```bash
python3 bench/verify_checksums.py --build --lang c <lang>    # quick pairwise check
python3 bench/verify_checksums.py --build                    # all languages; must exit 0
python3 bench/verify_checksums.py --strict --lang c <lang>   # raw stdout identical too
make build && make list                                       # Docker: is <lang> detected?
make loop LANGS="c <lang>"                                    # smoke benchmark
```

If the toolchain is not on the host, verify inside the container:
`docker compose run --rm --entrypoint bash benchmarks -c "cd /app && python3 bench/verify_checksums.py"`.
See the `core-bench-verify` skill for interpreting failures.

## 6. Review

Delegate to the **benchmark-fairness-reviewer** subagent with the list of changed files. Fix
every `critical`/`major` finding before reporting done. In the final message, list the files
changed, the verify result, and any caveat the README now documents.
