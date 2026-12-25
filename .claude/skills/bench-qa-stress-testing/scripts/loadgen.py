#!/usr/bin/env python3
"""Closed- or open-loop HTTP/1.1 load generator (stdlib threads + http.client, keep-alive).

    # closed loop: 16 workers as fast as possible for 20 s after a 2 s warm-up
    python3 loadgen.py --url http://127.0.0.1:18080/items/1 --concurrency 16 --duration 20 --warmup 2

    # writes with unique bodies ({n} = global sequence number, {worker}, {rand})
    python3 loadgen.py --url http://127.0.0.1:18080/items --method POST --json \
        --body '{"name": "item-{n}", "qty": {rand}}' --expect-status 201 --concurrency 32 --duration 15

    # open loop at a fixed 500 req/s: latency measured from the *intended* send time
    # (no coordinated omission) - compare technologies at the same offered load
    python3 loadgen.py --url http://127.0.0.1:18080/items --rate 500 --concurrency 32 --duration 30

    # mixed workload + server memory sampling (soak):  mix.json = [{"method": "GET", "path": "/items",
    #   "weight": 8}, {"method": "POST", "path": "/items", "body": {"name": "x{n}"}, "weight": 2, "expect": "201"}]
    python3 loadgen.py --url http://127.0.0.1:18080 --mix mix.json --duration 300 --rss-pid $SERVER_PID

Output JSON (stdout or --out): requests, ok, errors, error_rate, rps, ok_rps, latency_ms (successful
requests: mean/p50/p90/p95/p99/max), status histogram, error kinds (connect/timeout/reset/protocol/
status), per-second timeline [{t, requests, errors, p99_ms}], and with --rss-pid the server tree RSS
samples (rss_kb_start/peak/end, rss_slope_kb_per_min). A run whose error_rate > 1 % is not a valid
throughput measurement: report the errors instead of the rps.

Note: one Python process tops out at a few thousand req/s. If every subject saturates the generator
(`client_cpu_bound: true` in the output), compare latency at a fixed --rate instead of max rps.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import socket
import sys
import threading
import time
import urllib.parse
from collections import Counter

PAGE_KB = os.sysconf("SC_PAGE_SIZE") // 1024


def tree_rss_kb(root: int) -> int:
    """Sum RSS of root and all descendants (by parent chain) plus its session members."""
    procs: dict[int, tuple[int, int]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                data = f.read()
            fields = data[data.rfind(b")") + 2:].split()
            procs[int(name)] = (int(fields[1]), int(fields[3]))  # ppid, session
        except (OSError, IndexError, ValueError):
            continue
    if root not in procs:
        return 0
    sid = procs[root][1]
    members = {root} | {p for p, (_, s) in procs.items() if s == sid and sid == root}
    changed = True
    while changed:
        changed = False
        for p, (pp, _) in procs.items():
            if pp in members and p not in members:
                members.add(p)
                changed = True
    total = 0
    for p in members:
        try:
            with open(f"/proc/{p}/statm", "rb") as f:
                total += int(f.read().split()[1]) * PAGE_KB
        except (OSError, IndexError, ValueError):
            pass
    return total


def pct(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    k = max(0, min(len(sorted_vals) - 1, int(round(q / 100.0 * len(sorted_vals) + 0.5)) - 1))
    return round(sorted_vals[k], 3)


def parse_expect(text: str) -> callable:
    parts = [p.strip() for p in text.split(",") if p.strip()]

    def ok(status: int) -> bool:
        for p in parts:
            if p.endswith("xx") and str(status)[0] == p[0]:
                return True
            if p.isdigit() and int(p) == status:
                return True
        return False
    return ok


class Request:
    def __init__(self, method: str, path: str, body: str | None, headers: dict, expect: str, weight: float):
        self.method, self.path, self.body, self.headers = method.upper(), path, body, headers
        self.expect = parse_expect(expect)
        self.weight = weight

    def render(self, n: int, worker: int, rng: random.Random) -> tuple[str, bytes | None]:
        def sub(s: str) -> str:
            return s.replace("{n}", str(n)).replace("{worker}", str(worker)).replace("{rand}", str(rng.randrange(1_000_000)))
        body = sub(self.body).encode() if self.body is not None else None
        return sub(self.path), body


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True, help="http://host:port[/path]; with --mix only host:port is used")
    ap.add_argument("--method", default="GET")
    b = ap.add_mutually_exclusive_group()
    b.add_argument("--body", help="request body; {n} {worker} {rand} are substituted")
    b.add_argument("--body-file")
    ap.add_argument("--json", action="store_true", help="add Content-Type: application/json")
    ap.add_argument("--header", action="append", default=[], metavar="'K: V'")
    ap.add_argument("--mix", help="JSON file: list of {method, path, body?, headers?, weight?, expect?}")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--duration", type=float, default=10.0, help="measured seconds (after warm-up)")
    ap.add_argument("--requests", type=int, default=0, help="stop after this many measured requests")
    ap.add_argument("--warmup", type=float, default=1.0)
    ap.add_argument("--rate", type=float, default=0.0, help="open loop: total offered requests/s (0 = closed loop)")
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--expect-status", default="2xx", help="e.g. 2xx or 200,201 (others count as errors)")
    ap.add_argument("--no-keepalive", action="store_true")
    ap.add_argument("--rss-pid", type=int, help="sample the RSS of this process tree every second")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    u = urllib.parse.urlsplit(a.url)
    host, port = u.hostname or "127.0.0.1", u.port or 80
    headers = {}
    for h in a.header:
        k, _, v = h.partition(":")
        headers[k.strip()] = v.strip()
    if a.json:
        headers.setdefault("Content-Type", "application/json")
    if a.mix:
        reqs = []
        for m in json.load(open(a.mix)):
            body = m.get("body")
            if body is not None and not isinstance(body, str):
                body = json.dumps(body)
            hd = dict(headers)
            hd.update(m.get("headers", {}))
            if body is not None:
                hd.setdefault("Content-Type", "application/json")
            reqs.append(Request(m.get("method", "GET"), m.get("path", "/"), body, hd, str(m.get("expect", a.expect_status)),
                                float(m.get("weight", 1))))
    else:
        body = open(a.body_file).read() if a.body_file else a.body
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        reqs = [Request(a.method, path, body, headers, a.expect_status, 1.0)]
    weights = [r.weight for r in reqs]

    seq = [0]
    seq_lock = threading.Lock()
    stop = threading.Event()
    t_start = time.monotonic()
    t_measure = t_start + a.warmup
    t_stop = t_measure + a.duration
    per_worker_interval = (a.concurrency / a.rate) if a.rate > 0 else 0.0
    records: list[list] = [[] for _ in range(a.concurrency)]  # (t_done, latency_ms, status or None, err_kind)
    measured = [0]

    def worker(w: int) -> None:
        rng = random.Random(f"{a.seed}:{w}")
        conn = None
        k = 0
        next_send = t_start + (w * per_worker_interval / max(1, a.concurrency))
        rec = records[w]
        while not stop.is_set():
            now = time.monotonic()
            if now >= t_stop:
                break
            if per_worker_interval:
                if next_send > now:
                    time.sleep(min(next_send - now, t_stop - now))
                    if time.monotonic() >= t_stop:
                        break
                intended = next_send
                next_send += per_worker_interval
            else:
                intended = time.monotonic()
            req = reqs[0] if len(reqs) == 1 else rng.choices(reqs, weights)[0]
            with seq_lock:
                seq[0] += 1
                n = seq[0]
            path, body = req.render(n, w, rng)
            status, err = None, None
            try:
                if conn is None:
                    conn = http.client.HTTPConnection(host, port, timeout=a.timeout)
                    conn.connect()
                    conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                hd = dict(req.headers)
                if a.no_keepalive:
                    hd["Connection"] = "close"
                conn.request(req.method, path, body=body, headers=hd)
                resp = conn.getresponse()
                resp.read()
                status = resp.status
                if a.no_keepalive or (resp.getheader("Connection") or "").lower() == "close":
                    conn.close()
                    conn = None
                if not req.expect(status):
                    err = "status"
            except (socket.timeout, TimeoutError):
                err = "timeout"
            except ConnectionRefusedError:
                err = "connect"
            except (ConnectionResetError, BrokenPipeError):
                err = "reset"
            except (http.client.HTTPException, OSError) as e:
                err = "protocol" if isinstance(e, http.client.HTTPException) else "connect"
            if err and err != "status" and conn is not None:
                conn.close()
                conn = None
            done = time.monotonic()
            if done >= t_measure and intended >= t_measure - (per_worker_interval or 0):
                rec.append((done, (done - intended) * 1000.0, status, err))
                if a.requests:
                    with seq_lock:
                        measured[0] += 1
                        if measured[0] >= a.requests:
                            stop.set()
            k += 1
            if err in ("connect",):
                time.sleep(0.05)  # don't spin on a dead server
        if conn is not None:
            conn.close()

    rss_samples: list[tuple[float, int]] = []

    def sampler() -> None:
        while not stop.is_set():
            rss_samples.append((round(time.monotonic() - t_start, 2), tree_rss_kb(a.rss_pid)))
            stop.wait(1.0)

    cpu0 = time.process_time()
    threads = [threading.Thread(target=worker, args=(w,), daemon=True) for w in range(a.concurrency)]
    if a.rss_pid:
        threading.Thread(target=sampler, daemon=True).start()
    for t in threads:
        t.start()
    for t in threads:
        t.join(a.warmup + a.duration + a.timeout + 10)
    stop.set()
    elapsed_measured = max(1e-9, min(time.monotonic(), t_stop) - t_measure)
    cpu_used = time.process_time() - cpu0

    allrec = [r for rec in records for r in rec]
    allrec.sort()
    if a.requests and allrec:
        elapsed_measured = max(1e-9, allrec[-1][0] - t_measure)
    ok_lat = sorted(r[1] for r in allrec if r[3] is None)
    statuses = Counter(str(r[2]) for r in allrec if r[2] is not None)
    errs = Counter(r[3] for r in allrec if r[3] is not None)
    n_err = sum(errs.values())
    buckets: dict[int, list] = {}
    for r in allrec:
        buckets.setdefault(int(r[0] - t_measure), []).append(r)
    timeline = []
    for sec in sorted(buckets):
        bucket = buckets[sec]
        lat = sorted(r[1] for r in bucket if r[3] is None)
        timeline.append({"t": sec, "requests": len(bucket), "errors": sum(1 for r in bucket if r[3]),
                         "p99_ms": pct(lat, 99)})
    out = {
        "target": f"{host}:{port}", "requests_spec": [{"method": r.method, "path": r.path, "weight": r.weight} for r in reqs],
        "mode": "open_loop" if a.rate else "closed_loop", "offered_rate": a.rate or None,
        "concurrency": a.concurrency, "warmup_s": a.warmup, "duration_s": round(elapsed_measured, 3),
        "requests": len(allrec), "ok": len(ok_lat), "errors": n_err,
        "error_rate": round(n_err / len(allrec), 5) if allrec else None,
        "rps": round(len(allrec) / elapsed_measured, 2), "ok_rps": round(len(ok_lat) / elapsed_measured, 2),
        "latency_ms": {"mean": round(sum(ok_lat) / len(ok_lat), 3) if ok_lat else None, "p50": pct(ok_lat, 50),
                       "p90": pct(ok_lat, 90), "p95": pct(ok_lat, 95), "p99": pct(ok_lat, 99),
                       "max": round(ok_lat[-1], 3) if ok_lat else None},
        "status": dict(statuses), "error_kinds": dict(errs),
        "client_cpu_s": round(cpu_used, 2),
        "client_cpu_bound": cpu_used / max(1e-9, a.warmup + elapsed_measured) > 0.9,
        "valid_measurement": bool(allrec) and n_err / len(allrec) <= 0.01,
        "timeline": timeline,
    }
    if a.rss_pid:
        vals = [v for _, v in rss_samples if v]
        out["rss_samples"] = rss_samples
        if vals:
            out["rss_kb_start"], out["rss_kb_peak"], out["rss_kb_end"] = vals[0], max(vals), vals[-1]
            span_min = (rss_samples[-1][0] - rss_samples[0][0]) / 60.0
            if span_min > 0 and len(vals) >= 3:
                # least-squares slope over the samples
                xs = [t for t, v in rss_samples if v]
                mx, my = sum(xs) / len(xs), sum(vals) / len(vals)
                den = sum((x - mx) ** 2 for x in xs) or 1e-9
                out["rss_slope_kb_per_min"] = round(sum((x - mx) * (y - my) for x, y in zip(xs, vals)) / den * 60, 1)
    text = json.dumps(out, indent=2)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
    else:
        print(text)
    lat = out["latency_ms"]
    print(f"loadgen: {out['requests']} req in {out['duration_s']}s = {out['rps']} rps, errors {n_err} "
          f"({out['error_rate']}), p50 {lat['p50']} ms p99 {lat['p99']} ms, statuses {dict(statuses)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
