#!/usr/bin/env python3
"""Cross-language checksum verifier for the core_language suite.

Runs every available language implementation on every task at *tiny* sizes,
parses the checksum each program prints, and checks that all languages agree.
It is a correctness gate, not a benchmark: nothing is timed, invocations run in
parallel, and the whole thing finishes in seconds.

    python3 bench/verify_checksums.py                 # verify what is already in bin/
    python3 bench/verify_checksums.py --build         # (re)build via the Makefile local targets first
    python3 bench/verify_checksums.py --lang c rust python --task loop matmul
    python3 bench/verify_checksums.py --strict        # raw stdout must match too, not just the value

Exit status: 0 = all compared languages agree, 1 = mismatch / crash / timeout,
2 = nothing could be compared (fewer than 2 languages available).

What is checked
  * every case below, for every language: exit code 0 and a parseable checksum
  * all languages produce the same *normalised* checksum per case
    (64-bit integers compared modulo 2**64, floats compared as "%.4f")
  * cross-task invariant per language: matmul_opt(N, T) == matmul(N)
    (cache blocking + row partitioning preserves the float accumulation order)
  * raw stdout differences that normalise to the same value (e.g. a signed vs
    unsigned 64-bit print, or a different float format) are reported as format
    warnings; with --strict they fail the run.

Language commands come from run_benchmarks.LANGUAGES (single source of truth);
build steps are the Makefile local targets (`make <lang>`). Missing toolchains
and missing artifacts are skipped with a note. config.toml [languages] toggles
are ignored on purpose: a disabled language must still be correct.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import shutil
import subprocess
import sys
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SUITE_DIR = os.path.dirname(SCRIPT_DIR)

MASK64 = (1 << 64) - 1

# Tiny cases: (case id, task, args). Sizes are chosen to exercise edge paths
# (loop_opt remainder handling + uneven thread partitions, matmul tiles that do
# not divide N, more threads than rows) while staying fast even in CPython.
CASES = [
    ("loop/1000", "loop", [1000]),
    ("loop/100003", "loop", [100003]),
    ("loop_opt/100003x1", "loop_opt", [100003, 1]),
    ("loop_opt/100003x3", "loop_opt", [100003, 3]),
    ("loop_opt/1000x4", "loop_opt", [1000, 4]),
    ("matmul/37", "matmul", [37]),
    ("matmul/70", "matmul", [70]),
    ("matmul_opt/70x1", "matmul_opt", [70, 1]),
    ("matmul_opt/70x3", "matmul_opt", [70, 3]),
    ("matmul_opt/37x64", "matmul_opt", [37, 64]),  # T > N is clamped to N
    ("concurrency/10x1000", "concurrency", [10, 1000]),
    ("concurrency/100x500", "concurrency", [100, 500]),
    ("string/1000", "string", [1000]),
    ("string/100000", "string", [100000]),
]

# matmul_opt case -> matmul case that must give the identical checksum.
CROSS_TASK = {
    "matmul_opt/70x1": "matmul/70",
    "matmul_opt/70x3": "matmul/70",
    "matmul_opt/37x64": "matmul/37",
}

# Toolchain needed to build each language (Makefile local target of the same name).
BUILD_TOOLS = {
    "c": "gcc",
    "cpp": "g++",
    "rust": "cargo",
    "go": "go",
    "java": "javac",
    "mojo": "mojo",
}


def load_languages(bin_dir):
    """Import the runner's LANGUAGES map with BIN_DIR/APP_DIR pointing at this suite."""
    os.environ["BIN_DIR"] = bin_dir
    os.environ.setdefault("APP_DIR", SUITE_DIR)
    sys.path.insert(0, SCRIPT_DIR)
    import run_benchmarks  # noqa: E402  (module-level constants read the env above)

    return dict(run_benchmarks.LANGUAGES)


def artifact_ok(cmd):
    """The command's executable is resolvable and every absolute-path arg exists."""
    exe = cmd[0]
    if os.path.isabs(exe) or "/" in exe:
        if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
            return False, f"artifact missing: {exe}"
    elif shutil.which(exe) is None:
        return False, f"runtime not on PATH: {exe}"
    for arg in cmd[1:]:
        if os.path.isabs(arg):
            if not os.path.exists(arg):
                return False, f"artifact missing: {arg}"
            if os.path.isdir(arg) and not os.listdir(arg):
                return False, f"artifact missing: {arg} is empty"
    return True, ""


def build(langs, bin_dir):
    """Build each requested language with its Makefile local target."""
    notes = {}
    # The Makefile recipes use `../$(BIN)` from the rust/ and go/ subdirs, so BIN
    # must be a path relative to the suite dir.
    bin_rel = os.path.relpath(bin_dir, SUITE_DIR)
    if bin_rel.split(os.sep)[0] == os.pardir:
        print(f"! --build needs --bin-dir inside {SUITE_DIR}; skipping build")
        return notes
    if shutil.which("make") is None:
        print("! make not found; cannot --build (artifacts already in bin/ are still used)")
        return notes
    for lang in langs:
        tool = BUILD_TOOLS.get(lang)
        if tool is None:  # interpreted (python): nothing to build
            continue
        if shutil.which(tool) is None:
            notes[lang] = f"toolchain not found: {tool}"
            print(f"- {lang:<6} build skipped ({tool} not on PATH)")
            continue
        print(f"- {lang:<6} building (make {lang}) ...", flush=True)
        proc = subprocess.run(
            ["make", "--no-print-directory", "-C", SUITE_DIR, f"BIN={bin_rel}", lang],
            capture_output=True, text=True,
        )
        out = (proc.stdout + proc.stderr).strip()
        if proc.returncode != 0 or "not found, skipping" in out:
            notes[lang] = "build failed"
            print(f"  build FAILED (exit {proc.returncode}):\n" + _indent(out[-2000:]))
    return notes


def _indent(text, prefix="    "):
    return "\n".join(prefix + line for line in text.splitlines())


def normalise(task, stdout):
    """Return the canonical checksum string for a task's stdout, or raise ValueError."""
    tokens = stdout.split()
    if task in ("loop", "loop_opt", "concurrency"):
        if len(tokens) != 1:
            raise ValueError(f"expected 1 integer, got {stdout.strip()!r}")
        return str(int(tokens[0]) & MASK64)
    if task in ("matmul", "matmul_opt"):
        if len(tokens) != 1:
            raise ValueError(f"expected 1 float, got {stdout.strip()!r}")
        return f"{float(tokens[0]):.4f}"
    if task == "string":
        if len(tokens) != 3:
            raise ValueError(f"expected 'len checksum count7', got {stdout.strip()!r}")
        length, checksum, count7 = (int(t) for t in tokens)
        return f"{length} {checksum & 0xFFFFFFFF} {count7}"
    raise ValueError(f"no normaliser for task {task!r}")


def run_case(cmd, task, args, timeout):
    """Run one invocation -> (status, value, raw, detail). status: ok|error|timeout."""
    argv = list(cmd) + [task] + [str(a) for a in args]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              cwd=SUITE_DIR)
    except subprocess.TimeoutExpired:
        return "timeout", None, "", f"timed out after {timeout}s"
    except OSError as e:
        return "error", None, "", str(e)
    raw = proc.stdout.strip()
    if proc.returncode != 0:
        return "error", None, raw, f"exit {proc.returncode}: {proc.stderr.strip()[-300:]}"
    try:
        return "ok", normalise(task, proc.stdout), raw, ""
    except ValueError as e:
        return "error", None, raw, str(e)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", action="store_true",
                    help="build artifacts first via the Makefile local targets")
    ap.add_argument("--lang", nargs="*", metavar="NAME", help="only these languages")
    ap.add_argument("--task", nargs="*", metavar="NAME", help="only these base tasks")
    ap.add_argument("--strict", action="store_true",
                    help="also fail when raw stdout differs but normalises equal")
    ap.add_argument("--timeout", type=float, default=60.0,
                    help="per-invocation timeout in seconds (default 60)")
    ap.add_argument("--bin-dir", default=os.environ.get("BIN_DIR", os.path.join(SUITE_DIR, "bin")),
                    help="where compiled artifacts live (default core_language/bin)")
    ap.add_argument("-j", "--jobs", type=int, default=min(8, os.cpu_count() or 2),
                    help="parallel invocations (default min(8, cpus))")
    args = ap.parse_args()

    bin_dir = os.path.abspath(args.bin_dir)
    languages = load_languages(bin_dir)
    if args.lang:
        unknown = sorted(set(args.lang) - set(languages))
        if unknown:
            raise SystemExit(f"unknown language(s): {unknown}; known: {list(languages)}")
        languages = {k: v for k, v in languages.items() if k in args.lang}

    cases = CASES
    if args.task:
        known_tasks = {c[1] for c in CASES}
        unknown = sorted(set(args.task) - known_tasks)
        if unknown:
            raise SystemExit(f"unknown task(s): {unknown}; known: {sorted(known_tasks)}")
        cases = [c for c in CASES if c[1] in args.task]

    build_notes = build(list(languages), bin_dir) if args.build else {}

    active, skipped = {}, {}
    for lang, cmd in languages.items():
        ok, why = artifact_ok(cmd)
        if ok:
            active[lang] = cmd
        else:
            skipped[lang] = build_notes.get(lang, why)

    print(f"\nLanguages verified: {', '.join(active) or '(none)'}")
    for lang, why in skipped.items():
        hint = " (try --build)" if why.startswith("artifact") and not args.build else ""
        print(f"  skipped {lang}: {why}{hint}")
    if len(active) < 2:
        print("\nNeed at least 2 languages to compare checksums.")
        return 2

    # Run everything in parallel; timing does not matter here.
    jobs = {}
    with cf.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for case_id, task, targs in cases:
            for lang, cmd in active.items():
                jobs[(case_id, lang)] = pool.submit(run_case, cmd, task, targs, args.timeout)
    res = {key: fut.result() for key, fut in jobs.items()}

    failures, warnings = [], []
    rows = []
    for case_id, _task, _ in cases:
        per = {lang: res[(case_id, lang)] for lang in active}
        values = Counter(v[1] for v in per.values() if v[0] == "ok")
        ref = values.most_common(1)[0][0] if values else None
        raws = Counter(v[2] for v in per.values() if v[0] == "ok" and v[1] == ref)
        ref_raw = raws.most_common(1)[0][0] if raws else None
        cells = {}
        for lang, (status, value, raw, detail) in per.items():
            if status != "ok":
                cells[lang] = "TIMEOUT" if status == "timeout" else "ERROR"
                failures.append(f"{case_id} [{lang}] {status}: {detail}"
                                + (f" (stdout: {raw!r})" if raw else ""))
            elif value != ref:
                cells[lang] = "DIFF"
                failures.append(f"{case_id} [{lang}] checksum {value} != majority {ref}")
            elif raw != ref_raw:
                cells[lang] = "fmt"
                msg = f"{case_id} [{lang}] prints {raw!r} where others print {ref_raw!r}"
                (failures if args.strict else warnings).append(msg + " (same value)")
            else:
                cells[lang] = "ok"
        rows.append((case_id, ref if ref is not None else "-", cells))

    # Cross-task invariant: matmul_opt == matmul, per language.
    case_ids = {c[0] for c in cases}
    for opt_case, base_case in CROSS_TASK.items():
        if opt_case not in case_ids or base_case not in case_ids:
            continue
        for lang in active:
            a, b = res[(opt_case, lang)], res[(base_case, lang)]
            if a[0] == "ok" and b[0] == "ok" and a[1] != b[1]:
                failures.append(f"{opt_case} [{lang}] = {a[1]} but {base_case} = {b[1]} "
                                "(matmul_opt must equal matmul)")

    # Table: case | reference checksum | one status column per language.
    langs = list(active)
    ref_w = min(max(len(r[1]) for r in rows), 32)
    case_w = max(len(r[0]) for r in rows)
    col_w = max(7, max(len(lang) for lang in langs))
    header = (f"{'case':<{case_w}}  {'checksum':<{ref_w}}  "
              + "  ".join(f"{lang:<{col_w}}" for lang in langs))
    print()
    print(header)
    print("-" * len(header))
    for case_id, ref, cells in rows:
        ref_txt = ref if len(ref) <= ref_w else ref[: ref_w - 3] + "..."
        print(f"{case_id:<{case_w}}  {ref_txt:<{ref_w}}  "
              + "  ".join(f"{cells[lang]:<{col_w}}" for lang in langs))

    if warnings:
        print("\nFormat warnings (same value, different stdout; --strict makes these fail):")
        for w in warnings:
            print("  " + w)
    if failures:
        print(f"\nFAILED: {len(failures)} problem(s):")
        for f in failures:
            print("  " + f)
        return 1
    print(f"\nOK: {len(langs)} languages agree on all {len(rows)} cases"
          + (f" ({len(warnings)} format warning(s))" if warnings else "") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(main())
