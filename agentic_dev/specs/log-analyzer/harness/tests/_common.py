"""Shared helpers for the log-analyzer acceptance tests (not a test module).

The oracle is written from SPEC.md alone. Tests parse output leniently (any
whitespace); the exact text formats are asserted by dedicated tests, so one
formatting bug does not fail the whole suite.
"""
from __future__ import annotations

import json
import random
import re

from harness_lib import expect_empty_stdout, expect_exit, expect_stderr_nonempty

LINE = re.compile(rb"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z ([0-9A-Fa-f:.]+) ([A-Z]+) (/[!-~]*) (\d{3}) (\d{1,12}) (\d{1,9})")
DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
SUMMARY_KEYS = ["requests", "malformed", "unique_ips", "total_bytes", "status_1xx", "status_2xx", "status_3xx",
                "status_4xx", "status_5xx", "p50_ms", "p90_ms", "p99_ms"]


def b(data) -> bytes:
    return data.encode("utf-8") if isinstance(data, str) else data


def line(ts="2026-03-14T09:00:00Z", ip="10.0.0.1", method="GET", path="/index.html", status=200, nbytes=512,
         ms=12) -> str:
    return f"{ts} {ip} {method} {path} {status} {nbytes} {ms}\n"


def parse(data):
    """[(ip, path, status, bytes, ms)] for every request, plus the malformed count."""
    reqs, bad = [], 0
    for raw in b(data).split(b"\n"):
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        if not raw:
            continue
        m = LINE.fullmatch(raw)
        ok = False
        if m:
            y, mo, d, h, mi, s = (int(m.group(i)) for i in range(1, 7))
            leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
            ok = (1970 <= y <= 9999 and 1 <= mo <= 12 and h <= 23 and mi <= 59 and s <= 59
                  and 1 <= d <= DAYS[mo - 1] + (mo == 2 and leap) and 100 <= int(m.group(10)) <= 599)
        if ok:
            reqs.append((m.group(7).decode(), m.group(9).decode(), m.group(10).decode(), int(m.group(11)),
                         int(m.group(12))))
        else:
            bad += 1
    return reqs, bad


def pct(values, k):
    if not values:
        return None
    v = sorted(values)
    return v[-(-k * len(v) // 100) - 1]


def oracle_summary(data) -> dict:
    reqs, bad = parse(data)
    s = {"requests": len(reqs), "malformed": bad, "unique_ips": len({r[0] for r in reqs}),
         "total_bytes": sum(r[3] for r in reqs)}
    for c in "12345":
        s[f"status_{c}xx"] = sum(1 for r in reqs if r[2][0] == c)
    for k in (50, 90, 99):
        s[f"p{k}_ms"] = pct([r[4] for r in reqs], k)
    return s


def oracle_top(data, by="path", limit=10) -> list[tuple[int, str]]:
    reqs, _ = parse(data)
    idx = {"ip": 0, "path": 1, "status": 2}[by]
    counts: dict[str, int] = {}
    for r in reqs:
        counts[r[idx]] = counts.get(r[idx], 0) + 1
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].encode()))[:limit]
    return [(n, k) for k, n in items]


def summary_text(s: dict) -> str:
    return "".join(f"{k}: {'-' if s[k] is None else s[k]}\n" for k in SUMMARY_KEYS)


def parse_summary(r) -> dict:
    """Lenient: 'key: value' lines in any order and spacing; '-' -> None."""
    got = {}
    for ln in r.stdout.splitlines():
        if not ln.strip():
            continue
        if ":" not in ln:
            raise AssertionError(f"summary line is not 'key: value': {ln[:120]!r}\n{r.describe(300)}")
        k, _, v = ln.partition(":")
        v = v.strip()
        got[k.strip()] = None if v == "-" else (int(v) if re.fullmatch(r"-?\d+", v) else v)
    return got


def check_summary(ctx, args, data, keys=None, what="summary", stdin=True):
    r = ctx.run(["summary", *args], stdin=b(data) if stdin else None)
    expect_exit(r, 0, what)
    got, exp = parse_summary(r), oracle_summary(data)
    wrong = [f"{k}: expected {exp[k]!r}, got {got.get(k, '<missing>')!r}"
             for k in (keys or SUMMARY_KEYS) if got.get(k, "<missing>") != exp[k]]
    if wrong:
        raise AssertionError(f"{what}: " + "; ".join(wrong))
    return r


def parse_top(r) -> list[tuple[int, str]]:
    out = []
    for i, ln in enumerate(r.stdout.splitlines(), 1):
        if not ln.strip():
            continue
        m = re.fullmatch(r"\s*(\d+)\s+(\S+)\s*", ln)
        if not m:
            raise AssertionError(f"top line {i} is not '<count><TAB><key>': {ln[:120]!r}\n{r.describe(300)}")
        out.append((int(m.group(1)), m.group(2)))
    return out


def check_top(ctx, args, data, by="path", limit=10, what="top", stdin=True):
    r = ctx.run(["top", *args], stdin=b(data) if stdin else None)
    expect_exit(r, 0, what)
    got, exp = parse_top(r), oracle_top(data, by, limit)
    if got != exp:
        raise AssertionError(f"{what}: expected {exp[:8]!r}{' ...' if len(exp) > 8 else ''}, "
                             f"got {got[:8]!r}{' ...' if len(got) > 8 else ''} ({len(exp)} vs {len(got)} entries)")
    return r


def expect_json_doc(r, what):
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise AssertionError(f"{what}: stdout is not one JSON document ({e})\n{r.describe(300)}")


def expect_error(r, code: int, what: str = "") -> None:
    expect_exit(r, code, what)
    expect_empty_stdout(r, what)
    expect_stderr_nonempty(r, what)


def random_log(seed: int, n: int = 2000, bad_every: int = 23) -> str:
    rng = random.Random(seed)
    ips = [f"10.0.{rng.randint(0, 3)}.{rng.randint(0, 40)}" for _ in range(60)] + ["::1", "fe80::A1", "fe80::a1"]
    paths = ["/", "/index.html", "/api/items", "/api/items?id=7", "/B", "/a", "/a/b#frag", "/static/app.js"]
    out = []
    for i in range(n):
        if bad_every and i % bad_every == 7:
            out.append(rng.choice(["garbage\n", line(ms="x"), line(status=700), " " + line(), "\n", line()[:-2] + "\n"]))
            continue
        out.append(line(ts=f"2026-03-{rng.randint(1, 31):02d}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:00Z",
                        ip=rng.choice(ips), method=rng.choice(["GET", "GET", "POST", "PURGE"]),
                        path=rng.choice(paths), status=rng.choice([200, 200, 201, 301, 304, 404, 500, 101]),
                        nbytes=rng.randint(0, 10 ** 6), ms=int(rng.expovariate(1 / 40))))
    return "".join(out)
