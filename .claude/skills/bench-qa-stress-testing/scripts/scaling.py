#!/usr/bin/env python3
"""Input-size scaling test for a CLI: does time grow linearly and memory stay flat?

Generates deterministic inputs of each size with gen_input.py (same directory), runs the
command --repeats times per size, and fits log-log exponents:
  time_exponent ~1.0 linear | 1.15-1.4 slightly superlinear | >1.4 superlinear (O(n log n) ~1.05-1.1)
  rss_exponent  <0.2 flat (streaming) | 0.2-0.8 sublinear | >0.8 proportional to input (buffers it all)

    python3 scaling.py --sizes 16M,64M,256M --kind words --unique-words 50000 --repeats 2 \
        --out evidence/performance-tester/scaling_words.json -- bash subject/scripts/run.sh {input}
    # no {input} => the file is fed on stdin
    python3 scaling.py --sizes 8M,32M,128M --kind repeat --token hello -- bash subject/scripts/run.sh --top 5

Per run it records wall_s, peak_rss_kb (wait4 rusage: largest process of the tree), exit code,
stdout bytes and timeouts. A size whose runs fail (non-zero exit / timeout) is reported and left out
of the fit. Inputs are cached in --work-dir (default /tmp/qa-scaling) and deleted unless --keep-inputs.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True  # never leave __pycache__ next to the plugin scripts
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_input  # noqa: E402


def measure(cmd: list[str], stdin_path: str | None, timeout: float) -> dict:
    out = tempfile.TemporaryFile()
    err = tempfile.TemporaryFile()
    stdin = open(stdin_path, "rb") if stdin_path else subprocess.DEVNULL
    t0 = time.monotonic()
    p = subprocess.Popen(cmd, stdin=stdin, stdout=out, stderr=err, start_new_session=True)
    box: dict = {}

    def waiter() -> None:
        _, status, ru = os.wait4(p.pid, 0)
        box.update(t=time.monotonic(), status=status, rss=ru.ru_maxrss)

    th = threading.Thread(target=waiter, daemon=True)
    th.start()
    th.join(timeout)
    timed_out = th.is_alive()
    if timed_out:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                pass
            th.join(3)
            if not th.is_alive():
                break
    try:
        os.killpg(p.pid, signal.SIGKILL)  # leftovers
    except ProcessLookupError:
        pass
    if stdin_path:
        stdin.close()
    code = os.waitstatus_to_exitcode(box["status"]) if "status" in box else None
    p.returncode = code if code is not None else -9
    out.seek(0, 2)
    err.seek(0)
    res = {"wall_s": round(box.get("t", time.monotonic()) - t0, 4), "peak_rss_kb": box.get("rss"),
           "exit_code": code, "timed_out": timed_out, "stdout_bytes": out.tell(),
           "stderr_head": err.read(500).decode("utf-8", "backslashreplace")}
    out.close()
    err.close()
    return res


def loglog_slope(xs: list[float], ys: list[float]) -> float | None:
    pts = [(math.log(x), math.log(y)) for x, y in zip(xs, ys) if x > 0 and y and y > 0]
    if len(pts) < 2:
        return None
    mx = sum(p[0] for p in pts) / len(pts)
    my = sum(p[1] for p in pts) / len(pts)
    den = sum((p[0] - mx) ** 2 for p in pts)
    return round(sum((p[0] - mx) * (p[1] - my) for p in pts) / den, 3) if den else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sizes", default="16M,64M,256M", help="comma-separated sizes (1x, 4x, 16x recommended)")
    ap.add_argument("--kind", default="words")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--unique-words", type=int, default=10000)
    ap.add_argument("--token", default="hello")
    ap.add_argument("--case", default="lower")
    ap.add_argument("--malformed-rate", type=float, default=0.0)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--timeout", type=float, default=300.0, help="per run (default 300 s)")
    ap.add_argument("--work-dir", default="/tmp/qa-scaling")
    ap.add_argument("--keep-inputs", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    template = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not template:
        ap.error("missing command after --")
    os.makedirs(a.work_dir, exist_ok=True)
    sizes = [gen_input.parse_size(s) for s in a.sizes.split(",")]
    rows = []
    for size in sizes:
        path = os.path.join(a.work_dir, f"{a.kind}-{a.seed}-{a.unique_words}-{size}.in")
        if not os.path.exists(path):
            info = gen_input.generate(path, a.kind, size, a.seed, unique_words=a.unique_words, token=a.token,
                                      case=a.case, malformed_rate=a.malformed_rate)
        else:
            info = {"bytes": os.path.getsize(path)}
        file_mode = any("{input}" in t for t in template)
        cmd = [t.replace("{input}", path) for t in template]
        runs = [measure(cmd, None if file_mode else path, a.timeout) for _ in range(a.repeats)]
        good = [r for r in runs if r["exit_code"] == 0 and not r["timed_out"]]
        row = {"size_bytes": info["bytes"], "runs": runs, "ok": len(good) == len(runs)}
        if good:
            wall = statistics.median(r["wall_s"] for r in good)
            row.update(wall_s_median=round(wall, 4), wall_s_min=min(r["wall_s"] for r in good),
                       peak_rss_kb_max=max(r["peak_rss_kb"] or 0 for r in good),
                       throughput_mb_s=round(info["bytes"] / (1 << 20) / wall, 2) if wall > 0 else None)
        rows.append(row)
        print(f"size {info['bytes'] / (1 << 20):8.1f} MiB  wall {row.get('wall_s_median')} s  "
              f"rss {row.get('peak_rss_kb_max')} KB  ok={row['ok']}", file=sys.stderr)
        if not a.keep_inputs:
            os.remove(path)
    fit = [r for r in rows if r.get("wall_s_median")]
    xs = [r["size_bytes"] for r in fit]
    t_exp = loglog_slope(xs, [r["wall_s_median"] for r in fit])
    m_exp = loglog_slope(xs, [r["peak_rss_kb_max"] for r in fit])

    def t_label(e: float | None) -> str | None:
        if e is None:
            return None
        return "sublinear (startup-dominated?)" if e < 0.85 else "linear" if e <= 1.15 else \
            "slightly superlinear" if e <= 1.4 else "superlinear"

    def m_label(e: float | None) -> str | None:
        if e is None:
            return None
        return "flat (streaming)" if e < 0.2 else "sublinear" if e <= 0.8 else "proportional to input (not streaming)"

    growth = None
    if len(fit) >= 2 and fit[-1]["size_bytes"] != fit[0]["size_bytes"]:
        growth = round((fit[-1]["peak_rss_kb_max"] - fit[0]["peak_rss_kb_max"]) / 1024 /
                       ((fit[-1]["size_bytes"] - fit[0]["size_bytes"]) / (100 << 20)), 2)
    result = {"command": template, "kind": a.kind, "seed": a.seed, "unique_words": a.unique_words,
              "repeats": a.repeats, "sizes": rows, "time_exponent": t_exp, "time_scaling": t_label(t_exp),
              "rss_exponent": m_exp, "memory_scaling": m_label(m_exp),
              "rss_growth_mb_per_100mb_input": growth,
              "failed_sizes": [r["size_bytes"] for r in rows if not r["ok"]]}
    text = json.dumps(result, indent=2)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            f.write(text + "\n")
    else:
        print(text)
    print(f"time_exponent={t_exp} ({t_label(t_exp)})  rss_exponent={m_exp} ({m_label(m_exp)})  "
          f"rss growth {growth} MB per 100 MB input", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
