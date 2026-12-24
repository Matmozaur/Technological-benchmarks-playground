#!/usr/bin/env python3
"""Performance / resource workloads for specs/smoke-wordfreq (NFR-1).

usage: python3 perf_wordfreq.py <subject_dir> <out_dir>      (see ../run_perf.sh)

Workloads (sizes × HARNESS_PERF_SCALE, default 1.0):
  1. startup     — `--top 1` on a tiny stdin, 7 runs: startup time, baseline RSS
  2. corpus      — 200 MB generated text, ~50k-word Zipf vocabulary, mixed case and
                   punctuation, read from FILE, up to 3 runs: wall time, throughput,
                   peak RSS. Output is checked against the exact expected counts.
  3. flat memory — one repeated word, 50 MB vs 200 MB: peak RSS ratio (a streaming
                   implementation stays ≈ 1.0)
  4. unique      — 2M distinct words, each once: wall time, peak RSS (memory
                   proportional to unique words is expected; this measures how much)

Every run is validated; a run with wrong output does not produce a value. Per-run
timeout: HARNESS_PERF_RUN_TIMEOUT seconds (default 120).
"""
from __future__ import annotations

import os
import re
import sys

from harness_lib import perf

MB = 1_000_000
LINE_RE = re.compile(r"^\s*(\d+)\s+(\S+)\s*$")
RUN_TIMEOUT = float(os.environ.get("HARNESS_PERF_RUN_TIMEOUT", "120"))


def parse(stdout: str) -> list[tuple[int, str]]:
    out = []
    for i, line in enumerate(stdout.splitlines(), 1):
        if not line.strip():
            continue
        m = LINE_RE.match(line)
        if not m:
            raise AssertionError(f"line {i} is not '<count> <word>': {line[:120]!r}")
        out.append((int(m.group(1)), m.group(2)))
    return out


def expect_entries(expected: list[tuple[int, str]]):
    def check(r) -> str | None:
        got = parse(r.stdout)
        if got == expected:
            return None
        if len(got) != len(expected):
            return f"expected {len(expected)} entries, got {len(got)} (first: {got[:3]!r})"
        i = next(i for i, (g, e) in enumerate(zip(got, expected)) if g != e)
        return f"entry {i}: expected {expected[i]!r}, got {got[i]!r}"
    return check


def mb(kb: int | None) -> float | None:
    return None if not kb else kb / 1024.0


def workload(p: perf.PerfContext) -> None:
    s = p.scale
    corpus_bytes = max(200_000, int(200 * MB * s))
    rep_small = max(100_000, int(50 * MB * s))
    rep_large = 4 * rep_small
    n_unique = max(2_000, int(2_000_000 * s))
    big = f"{corpus_bytes / MB:g} MB"

    p.declare("throughput_mb_per_s", "MB/s", "higher", "performance",
              f"input MB / median wall time, {big} generated text (50k-word Zipf vocabulary) read from FILE")
    p.declare("wall_time_large_input_s", "s", "lower", "performance",
              f"median wall time for {big} of generated text (NFR-1 bound: 20 s for 200 MB)")
    p.declare("wall_time_unique_words_s", "s", "lower", "performance",
              f"median wall time for {n_unique} distinct words, each occurring once")
    p.declare("peak_rss_large_input_mb", "MB", "lower", "resource",
              f"peak RSS of the process tree on the {big} input")
    p.declare("peak_rss_unique_words_mb", "MB", "lower", "resource",
              f"peak RSS of the process tree on {n_unique} distinct words")
    p.declare("memory_growth_ratio_4x", "ratio", "lower", "resource",
              f"peak RSS on {rep_large / MB:g} MB / on {rep_small / MB:g} MB of one repeated word "
              "(streaming implementations stay near 1.0)")
    p.declare("startup_time_ms", "ms", "lower", "resource",
              "median wall time of `--top 1` on a 3-word stdin (process start-up incl. run.sh)")
    p.declare("baseline_rss_mb", "MB", "lower", "resource", "peak RSS of `--top 1` on a 3-word stdin")

    # 1. startup -----------------------------------------------------------
    p.log("startup: --top 1 on tiny stdin")
    t = perf.time_cli(p.subject, ["--top", "1"], stdin=b"hello world hello\n", repeats=7, timeout=60,
                      validate=expect_entries([(2, "hello")]))
    p.details["startup"] = t
    p.set("startup_time_ms", t["wall_s"] * 1000 if t["ok"] else None, error=t["error"])
    p.set("baseline_rss_mb", mb(t["peak_rss_kb"]) if t["ok"] else None,
          error=t["error"] or (None if t["peak_rss_kb"] else "RSS not measurable"))

    # 2. large corpus --------------------------------------------------------
    p.log(f"corpus: generating {big}")
    path = p.tmpdir / "corpus.txt"
    gen = perf.generate_text(path, corpus_bytes, vocab_size=50_000, seed=20261224)
    expected = sorted(((c, w) for w, c in gen["counts"].items()), key=lambda cw: (-cw[0], cw[1]))
    p.log(f"corpus: {gen['bytes']} bytes, {gen['words']} words, {gen['unique_words']} unique; timing")
    t = perf.time_cli(p.subject, [path], repeats=3, timeout=RUN_TIMEOUT, budget_s=60,
                      validate=expect_entries(expected))
    p.details["corpus"] = {"bytes": gen["bytes"], "words": gen["words"], "unique_words": gen["unique_words"], **t}
    if t["ok"]:
        p.set("wall_time_large_input_s", t["wall_s"])
        p.set("throughput_mb_per_s", gen["bytes"] / MB / max(t["wall_s"], 1e-6))
        p.set("peak_rss_large_input_mb", mb(t["peak_rss_kb"]), error=None if t["peak_rss_kb"] else "RSS not measurable")
        bound = 20.0 * gen["bytes"] / (200 * MB)
        p.note(f"NFR-1 time bound (20 s per 200 MB, scaled: {bound:.2f} s): "
               f"{'met' if t['wall_s'] < bound else 'NOT met'} ({t['wall_s']:.2f} s)")
    else:
        for name in ("wall_time_large_input_s", "throughput_mb_per_s", "peak_rss_large_input_mb"):
            p.set(name, None, error=t["error"])
        p.note(f"NFR-1: large input failed: {t['error']}")
    path.unlink(missing_ok=True)

    # 3. flat memory -----------------------------------------------------------
    p.log("flat memory: one repeated word, 1x vs 4x")
    unit = b"lorem Lorem LOREM "
    rss = {}
    errors = []
    for label, size in (("1x", rep_small), ("4x", rep_large)):
        rp = p.tmpdir / f"repeated_{label}.txt"
        info = perf.write_repeated(rp, size, unit)
        t = perf.time_cli(p.subject, [rp], repeats=1, timeout=RUN_TIMEOUT,
                          validate=expect_entries([(info["copies"] * 3, "lorem")]))
        p.details[f"repeated_{label}"] = {"bytes": size, **t}
        rp.unlink(missing_ok=True)
        if t["ok"] and t["peak_rss_kb"]:
            rss[label] = t["peak_rss_kb"]
        else:
            errors.append(f"{label}: {t['error'] or 'RSS not measurable'}")
    if len(rss) == 2:
        ratio = rss["4x"] / rss["1x"]
        p.set("memory_growth_ratio_4x", ratio)
        p.note(f"flat memory: {mb(rss['1x']):.1f} MB -> {mb(rss['4x']):.1f} MB (x{ratio:.2f}) "
               f"for {rep_small / MB:g} -> {rep_large / MB:g} MB of input")
    else:
        p.set("memory_growth_ratio_4x", None, error="; ".join(errors))

    # 4. many unique words -------------------------------------------------------
    p.log(f"unique: {n_unique} distinct words")
    up = p.tmpdir / "unique.txt"
    perf.generate_unique_words(up, n_unique)
    words_sorted = sorted(perf.unique_word(i) for i in range(n_unique))

    def check_unique(r) -> str | None:
        lines = [ln for ln in r.stdout.split("\n") if ln.strip()]
        if len(lines) != n_unique:
            return f"expected {n_unique} lines, got {len(lines)}"
        step = max(1, n_unique // 2000)
        for i in list(range(0, n_unique, step)) + [n_unique - 1]:
            m = LINE_RE.match(lines[i])
            if not m or int(m.group(1)) != 1 or m.group(2) != words_sorted[i]:
                return f"line {i}: expected '1 {words_sorted[i]}', got {lines[i][:60]!r}"
        return None

    t = perf.time_cli(p.subject, [up], repeats=2, timeout=RUN_TIMEOUT, budget_s=40, validate=check_unique)
    p.details["unique_words"] = {"words": n_unique, **t}
    if t["ok"]:
        p.set("wall_time_unique_words_s", t["wall_s"])
        p.set("peak_rss_unique_words_mb", mb(t["peak_rss_kb"]), error=None if t["peak_rss_kb"] else "RSS not measurable")
    else:
        p.set("wall_time_unique_words_s", None, error=t["error"])
        p.set("peak_rss_unique_words_mb", None, error=t["error"])
    up.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(perf.run_perf_main(workload))
