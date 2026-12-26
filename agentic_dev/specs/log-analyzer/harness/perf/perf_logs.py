#!/usr/bin/env python3
"""Performance workloads for specs/log-analyzer (NFR-1).

usage: python3 perf_logs.py <subject_dir> <out_dir>      (see ../run_perf.sh)

Sizes are multiplied by HARNESS_PERF_SCALE (default 1.0):
  1. startup  - `summary` on one line, 7 runs: start-up time
  2. summary  - 1M generated lines (~60 MB) from FILE: wall time, peak RSS
  3. top      - `top --by ip` on the same file: wall time
  4. memory   - same distinct values, 250k vs 1M lines: peak RSS ratio
Every run is validated against the exact expected output; a wrong answer gives no value.
"""
from __future__ import annotations

import os
import random
import re
import sys

from harness_lib import perf

RUN_TIMEOUT = float(os.environ.get("HARNESS_PERF_RUN_TIMEOUT", "120"))


def generate(path, n_lines: int, seed: int) -> dict:
    """Write a log with bounded distinct values; return the expected results."""
    rng = random.Random(seed)
    ips = [f"10.{i // 250 % 250}.{i % 250}.{i % 7}" for i in range(5000)]
    paths = [f"/api/v1/items/{i}" for i in range(1500)] + [f"/static/{i}.js?v={i % 9}" for i in range(500)]
    statuses = [200] * 14 + [201, 204, 301, 304, 400, 404, 404, 500, 503]
    ip_counts: dict[str, int] = {}
    durations: dict[int, int] = {}
    total = requests = bad = 0
    classes = {c: 0 for c in "12345"}
    chunk = []
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        for i in range(n_lines):
            if i % 37 == 5:
                chunk.append("2026-03-14T25:00:00Z 10.0.0.1 GET / 200 1 1\n" if i % 2 else "garbage line\n")
                bad += 1
            else:
                ip, st = rng.choice(ips), rng.choice(statuses)
                nb, ms = rng.randrange(0, 200_000), min(int(rng.expovariate(1 / 60)), 4999)
                chunk.append(f"2026-03-{1 + i % 28:02d}T{i % 24:02d}:{i % 60:02d}:{(i * 7) % 60:02d}Z {ip} GET "
                             f"{rng.choice(paths)} {st} {nb} {ms}\n")
                requests += 1
                total += nb
                classes[str(st)[0]] += 1
                ip_counts[ip] = ip_counts.get(ip, 0) + 1
                durations[ms] = durations.get(ms, 0) + 1
            if len(chunk) >= 10_000:
                fh.write("".join(chunk))
                chunk.clear()
        fh.write("".join(chunk))
    pct = {}
    for k in (50, 90, 99):
        rank, seen, pct[k] = -(-k * requests // 100), 0, None
        for v in sorted(durations):
            seen += durations[v]
            if seen >= rank:
                pct[k] = v
                break
    summary = {"requests": requests, "malformed": bad, "unique_ips": len(ip_counts), "total_bytes": total,
               **{f"status_{c}xx": classes[c] for c in "12345"}, **{f"p{k}_ms": pct[k] for k in (50, 90, 99)}}
    top = sorted(ip_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    return {"summary": summary, "top_ip": [(n, k) for k, n in top], "bytes": os.path.getsize(path)}


def check_summary(expected: dict):
    def check(r) -> str | None:
        got = {}
        for ln in r.stdout.splitlines():
            k, _, v = ln.partition(":")
            v = v.strip()
            got[k.strip()] = None if v == "-" else (int(v) if re.fullmatch(r"\d+", v) else v)
        wrong = [f"{k}: expected {v}, got {got.get(k)!r}" for k, v in expected.items() if got.get(k) != v]
        return "; ".join(wrong[:4]) or None
    return check


def check_top(expected: list):
    def check(r) -> str | None:
        got = []
        for ln in r.stdout.splitlines():
            m = re.fullmatch(r"\s*(\d+)\s+(\S+)\s*", ln)
            if m:
                got.append((int(m.group(1)), m.group(2)))
        return None if got == expected else f"expected {expected[:3]!r}..., got {got[:3]!r}..."
    return check


def mb(kb):
    return kb / 1024.0 if kb else None


def workload(p: perf.PerfContext) -> None:
    n = max(2_000, int(1_000_000 * p.scale))
    small = max(500, n // 4)
    p.declare("wall_time_summary_s", "s", "lower", "performance", f"median wall time of `summary` on {n} lines from FILE")
    p.declare("wall_time_top_s", "s", "lower", "performance", f"median wall time of `top --by ip` on {n} lines")
    p.declare("peak_rss_mb", "MB", "lower", "resource", f"peak RSS of `summary` on {n} lines")
    p.declare("memory_growth_ratio_4x", "ratio", "lower", "resource",
              f"peak RSS on {n} / on {small} lines with the same distinct values (streaming stays near 1.0)")
    p.declare("startup_time_ms", "ms", "lower", "resource", "median wall time of `summary` on a one-line stdin")

    one = "2026-03-14T09:00:00Z 10.0.0.1 GET / 200 1 7\n"
    t = perf.time_cli(p.subject, ["summary"], stdin=one.encode(), repeats=7, timeout=60,
                      validate=check_summary({"requests": 1, "p50_ms": 7}))
    p.details["startup"] = t
    p.set("startup_time_ms", t["wall_s"] * 1000 if t["ok"] else None, error=t["error"])

    p.log(f"generating {n} lines")
    big = p.tmpdir / "big.log"
    exp = generate(big, n, seed=2026)
    t = perf.time_cli(p.subject, ["summary", big], repeats=3, timeout=RUN_TIMEOUT, budget_s=60,
                      validate=check_summary(exp["summary"]))
    p.details["summary"] = {"lines": n, "bytes": exp["bytes"], **t}
    p.set("wall_time_summary_s", t["wall_s"] if t["ok"] else None, error=t["error"])
    p.set("peak_rss_mb", mb(t["peak_rss_kb"]) if t["ok"] else None,
          error=t["error"] or (None if t["peak_rss_kb"] else "RSS not measurable"))
    if t["ok"]:
        bound = 10.0 * n / 1_000_000
        p.note(f"NFR-1 time bound ({bound:.2f} s for {n} lines): {'met' if t['wall_s'] < bound else 'NOT met'} "
               f"({t['wall_s']:.2f} s)")
    big_rss = t["peak_rss_kb"] if t["ok"] else None

    t = perf.time_cli(p.subject, ["top", "--by", "ip", big], repeats=3, timeout=RUN_TIMEOUT, budget_s=60,
                      validate=check_top(exp["top_ip"]))
    p.details["top"] = t
    p.set("wall_time_top_s", t["wall_s"] if t["ok"] else None, error=t["error"])
    big.unlink(missing_ok=True)

    sp = p.tmpdir / "small.log"
    exp_small = generate(sp, small, seed=2026)
    t = perf.time_cli(p.subject, ["summary", sp], repeats=1, timeout=RUN_TIMEOUT,
                      validate=check_summary(exp_small["summary"]))
    p.details["memory_small"] = t
    sp.unlink(missing_ok=True)
    if t["ok"] and t["peak_rss_kb"] and big_rss:
        p.set("memory_growth_ratio_4x", big_rss / t["peak_rss_kb"])
    else:
        p.set("memory_growth_ratio_4x", None, error=t["error"] or "RSS not measurable or summary run failed")


if __name__ == "__main__":
    sys.exit(perf.run_perf_main(workload))
