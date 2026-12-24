---
name: core-bench-verify
description: Verify that every core_language implementation (C, C++, Rust, Go, Java, Python, Mojo) produces identical checksums. It runs bench/verify_checksums.py at tiny sizes, optionally rebuilding first, and interprets DIFF/ERROR/TIMEOUT/fmt results to find the faulty implementation. Use after changing any implementation, adding a language or task, before publishing benchmark numbers, or when the user asks whether the languages agree or are correct.
argument-hint: "[--build] [--lang ...] [--task ...] [--strict]"
allowed-tools: Read, Grep, Glob, Bash(python3 core_language/bench/verify_checksums.py*), Bash(python3 bench/verify_checksums.py*), Bash(make *), Bash(command -v *)
---

# Verify cross-language checksums

Arguments: `$ARGUMENTS`, passed through to the script.

## Run

From the repo root (or `core_language/`, dropping the prefix):

```bash
python3 core_language/bench/verify_checksums.py            # artifacts already in core_language/bin
python3 core_language/bench/verify_checksums.py --build    # rebuild with the Makefile local targets first
python3 core_language/bench/verify_checksums.py --lang c rust --task matmul_opt
python3 core_language/bench/verify_checksums.py --strict   # also require byte-identical stdout
```

Use `--build` whenever sources changed since the last build, because stale binaries give stale
answers. It takes seconds. Missing toolchains (often `java`/`javac` and `mojo` on a host) are
skipped with a note. To cover them, run inside the image:

```bash
cd core_language && make build && \
docker compose run --rm --entrypoint bash benchmarks -c "cd /app && python3 bench/verify_checksums.py"
```

Exit codes: `0` all agree, `1` mismatch, crash or timeout, `2` fewer than two languages available.

## Read the table

Rows are cases (`task/args`). The `checksum` column is the majority value. There is one column
per language:

| Cell | Meaning | Where to look |
| ---- | ------- | ------------- |
| `ok` | same value and same stdout as the majority | — |
| `fmt` | same value, different text (for example Java printing a signed `long`, or Mojo's default float format). A warning, which fails only with `--strict` | the `print` in that language's `main`. Prefer unsigned or `%.4f` output |
| `DIFF` | different value: a real correctness bug | see below |
| `ERROR` | non-zero exit or unparseable stdout | stderr is in the failure list. Check the usage/arg parsing and extra stdout prints |
| `TIMEOUT` | over `--timeout` (default 60 s) at tiny sizes | an infinite loop, or a deadlock in thread join |

Also check the **cross-task** lines: `matmul_opt(N,T)` must equal `matmul(N)` in every
language, because tiling and row partitioning keep the float accumulation order.

## Diagnose a DIFF

1. **Isolate it:** which cases differ? Only `T>1` cases point to partitioning (`t*n/T`
   rounding, the T clamp, threads writing the same output). Only non-multiple-of-4 `n` in
   `loop_opt` points to remainder handling. Only `N > 64` or N not a multiple of 64 points to
   tile bounds. Only `string` points to integer formatting or the u32 wrap.
2. **Check the constants:** `MUL = 6364136223846793005`, `MMBLOCK = 64`, the init formulas
   `(i*7+j*13)%100/10.0` and `(i*3+j*17)%100/10.0`, the seeds `1+tid` and `1,2,3,4`.
3. **Check the arithmetic:** u64 wrapping (Rust `wrapping_*`, Python `& MASK64`, Java is
   two's-complement), u32 wrap for the string checksum, and integer versus float division.
4. **Reproduce by hand:** `core_language/bin/<lang>_bench <task> <n> [m]` next to
   `python3 core_language/python/bench.py <task> <n> [m]` (the readable reference). Bisect
   sizes downward until the smallest failing `n`.
5. **Fix all affected languages in the same change.** If the majority is wrong (for example
   several languages share one bug), fix toward the written algorithm in the README and
   `core-bench-add-task`, not toward the majority vote.

After fixing, re-run with `--build`. Report the languages verified, the languages skipped and
why, and any `fmt` warnings. Don't call implementations equivalent when languages were skipped:
say which ones were not checked.
