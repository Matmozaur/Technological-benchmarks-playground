#!/usr/bin/env python3
"""Summarise core_language benchmark results as Markdown tables (stdlib only).

    python3 summarize.py [RESULTS_DIR] [--task NAME ...]

RESULTS_DIR defaults to core_language/results (relative to the repo root found
from this file). summary.json only holds the tasks of the *last* runner
invocation (e.g. `make loop` then `make matmul` leaves only matmul there), so
per-task hyperfine exports (<task>.json) are merged in for tasks it lacks; their
age is shown so stale numbers are visible.
"""
import argparse
import json
import os
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def load(results_dir):
    tasks, sources = {}, {}
    summary = {}
    path = os.path.join(results_dir, "summary.json")
    if os.path.isfile(path):
        with open(path) as f:
            summary = json.load(f)
        for label, per in (summary.get("results") or {}).items():
            tasks[label] = per
            sources[label] = "summary.json"
    for name in sorted(os.listdir(results_dir)):
        label, ext = os.path.splitext(name)
        if ext != ".json" or label == "summary" or label in tasks:
            continue
        try:
            with open(os.path.join(results_dir, name)) as f:
                data = json.load(f)
            tasks[label] = {r["command"]: {"mean": r.get("mean"), "stddev": r.get("stddev"),
                                           "min": r.get("min"), "max": r.get("max")}
                            for r in data["results"]}
            age = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(
                os.path.join(results_dir, name))))
            sources[label] = f"{name} (hyperfine export, {age})"
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return summary, tasks, sources


def fmt(v, d=4):
    return "-" if v is None else f"{v:.{d}f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results_dir", nargs="?", default=os.path.join(REPO, "core_language", "results"))
    ap.add_argument("--task", nargs="*")
    a = ap.parse_args()
    if not os.path.isdir(a.results_dir):
        raise SystemExit(f"No results directory at {a.results_dir}; run the benchmarks first.")
    summary, tasks, sources = load(a.results_dir)
    if not tasks:
        raise SystemExit(f"No results in {a.results_dir}; run the benchmarks first.")
    cfg = summary.get("config") or {}
    print(f"Generated: {summary.get('generated', '?')} | hyperfine runs={cfg.get('runs', '?')} "
          f"warmup={cfg.get('warmup', '?')} max_time={cfg.get('max_time_seconds', '?')}s")
    for label, per in tasks.items():
        if a.task and not any(label in (t, f"{t}_small", f"{t}_large") for t in a.task):
            continue  # "concurrency" selects concurrency_small + concurrency_large
        rows = sorted(((lang, s) for lang, s in per.items() if isinstance(s, dict)),
                      key=lambda x: (x[1].get("mean") is None, x[1].get("mean") or 0))
        best = next((s["mean"] for _, s in rows if s.get("mean")), None)
        print(f"\n### {label}  (source: {sources[label]})\n")
        print("| # | language | mean (s) | ± stddev | min | max | x fastest |")
        print("| --- | --- | --- | --- | --- | --- | --- |")
        for i, (lang, s) in enumerate(rows, 1):
            ratio = f"{s['mean'] / best:.2f}" if best and s.get("mean") is not None else "-"
            print(f"| {i} | {lang} | {fmt(s.get('mean'))} | {fmt(s.get('stddev'))} | "
                  f"{fmt(s.get('min'))} | {fmt(s.get('max'))} | {ratio} |")
    sizes = cfg.get("tasks")
    if sizes:
        print("\nTask sizes: " + "; ".join(
            f"{t}: " + ", ".join(f"{k}={v}" for k, v in p.items() if k != "enabled")
            for t, p in sizes.items() if p.get("enabled", True)))


if __name__ == "__main__":
    main()
