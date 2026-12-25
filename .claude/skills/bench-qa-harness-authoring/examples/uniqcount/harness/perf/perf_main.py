"""Perf workloads for uniqcount (NFR-1). Usage: python3 perf/perf_main.py <subject_dir> <out_dir>

Every metric is declared up front, so a crash/timeout still reports it (value null + error).
Every timed run is validated: a fast but wrong (or failing) run is not a measurement.
Sizes scale with HARNESS_PERF_SCALE (e.g. 0.01 for a quick self-check).
"""
import random

from harness_lib import perf


def write_lines(path, distinct, target_bytes, seed):
    """Deterministic input: `distinct` different lines, Zipf-like repetition, ~target_bytes.
    Returns (bytes_written, expected first output line)."""
    rng = random.Random(seed)
    vocab = [f"line-{i:07d}-{rng.randrange(16**6):06x}" for i in range(distinct)]
    weights = [1.0 / (k + 1) for k in range(distinct)]
    counts = [0] * distinct
    written = 0
    with open(path, "wb") as f:
        # every line once (exact distinct count), then 1 MiB blocks sampled from a fixed pool
        for i in range(distinct):
            counts[i] += 1
        first = "".join(v + "\n" for v in vocab).encode()
        f.write(first)
        written += len(first)
        pool = []
        for _ in range(8):
            idx = rng.choices(range(distinct), weights, k=40_000)
            pool.append((idx, "".join(vocab[i] + "\n" for i in idx).encode()))
        while written < target_bytes:
            idx, block = pool[rng.randrange(len(pool))]
            f.write(block)
            written += len(block)
            for i in idx:
                counts[i] += 1
    best = min(range(distinct), key=lambda i: (-counts[i], vocab[i]))
    return written, f"{counts[best]}\t{vocab[best]}"


def first_line_is(expected):
    def check(r):
        first = r.stdout.split("\n", 1)[0]
        return None if first == expected else f"first output line {first[:120]!r}, expected {expected!r}"
    return check


def workload(p):
    p.declare("wall_s_100mb", "s", "lower", "performance", "100 MB, 10k distinct lines, median of 3")
    p.declare("peak_rss_mb_100mb", "MB", "lower", "resource", "peak RSS on the 100 MB input")
    p.declare("wall_s_1m_distinct", "s", "lower", "performance", "1M distinct lines (~30 MB), median of 3")
    p.declare("peak_rss_mb_1m_distinct", "MB", "lower", "resource", "peak RSS with 1M distinct lines")
    p.declare("startup_s", "s", "lower", "resource", "1-line input, median of 5 (process start-up cost)")

    tiny = p.tmpdir / "tiny.txt"
    tiny.write_bytes(b"a\n")
    t = perf.time_cli(p.subject, [str(tiny)], repeats=5, timeout=30, validate=first_line_is("1\ta"))
    p.set("startup_s", t["wall_s"], error=t["error"])

    big = p.tmpdir / "big.txt"
    size, top = write_lines(big, 10_000, int(100e6 * p.scale), seed=1)
    p.log(f"generated {size} bytes; expected top line {top!r}")
    t = perf.time_cli(p.subject, [str(big)], repeats=3, warmup=1, timeout=120, budget_s=240,
                      validate=first_line_is(top))
    p.set("wall_s_100mb", t["wall_s"], error=t["error"])
    p.set("peak_rss_mb_100mb", t["peak_rss_kb"] / 1024 if t["peak_rss_kb"] else None, error=t["error"])
    big.unlink()

    many = p.tmpdir / "many.txt"
    size, top = write_lines(many, max(10, int(1_000_000 * p.scale)), 0, seed=2)
    t = perf.time_cli(p.subject, [str(many)], repeats=3, timeout=120, budget_s=240, validate=first_line_is(top))
    p.set("wall_s_1m_distinct", t["wall_s"], error=t["error"])
    p.set("peak_rss_mb_1m_distinct", t["peak_rss_kb"] / 1024 if t["peak_rss_kb"] else None, error=t["error"])


if __name__ == "__main__":
    raise SystemExit(perf.run_perf_main(workload))
