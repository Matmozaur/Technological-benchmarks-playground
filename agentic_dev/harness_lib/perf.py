"""Performance / stress helpers and ``perf.json`` writer (ARCHITECTURE.md §6).

Typical perf script (``harness/perf/perf_main.py``)::

    from harness_lib import perf

    def workload(p):                         # p: perf.PerfContext
        p.declare("wall_time_s", "s", "lower", "performance", "1 run on 100 MB")
        data = perf.generate_text(p.tmpdir / "in.txt", int(100e6 * p.scale), 50_000, seed=1)
        t = perf.time_cli(p.subject, [str(data["path"])], repeats=3)
        p.set("wall_time_s", t["wall_s"], error=t["error"])

    if __name__ == "__main__":
        perf.run_perf_main(workload)         # argv: <subject_dir> <out_dir>; always writes perf.json
"""
from __future__ import annotations

import argparse
import itertools
import json as _json
import math
import multiprocessing
import os
import random
import re
import shutil
import signal
import socket
import statistics
import sys
import tempfile
import threading
import time
import traceback
import warnings
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .subject import RunResult, Server, Subject

__all__ = [
    "time_cli", "http_load", "load_processes", "metric", "write_perf", "generate_text", "write_repeated",
    "generate_unique_words", "unique_word", "run_perf_main", "PerfContext", "percentile", "scale_factor",
    "SCHEMA_VERSION",
]

SCHEMA_VERSION = "1.0"
_BETTER = ("higher", "lower")
_KINDS = ("performance", "resource")


# ------------------------------------------------------------------ metrics
def metric(name: str, value: float | int | None, unit: str, better: str, kind: str,
           description: str = "", error: str | None = None) -> dict:
    """One perf.json metric. ``value`` None (or NaN/inf) requires/gets an ``error``."""
    if better not in _BETTER:
        raise ValueError(f"better must be one of {_BETTER}, got {better!r}")
    if kind not in _KINDS:
        raise ValueError(f"kind must be one of {_KINDS}, got {kind!r}")
    v: float | None
    if value is None or isinstance(value, bool):
        v = None
    else:
        try:
            v = float(value)
        except (TypeError, ValueError):
            v, error = None, error or f"non-numeric value {value!r}"
        else:
            if math.isnan(v) or math.isinf(v):
                v, error = None, error or f"invalid value {value!r}"
    if v is None and not error:
        error = "not measured"
    m = {"name": str(name), "value": None if v is None else (round(v, 6) if abs(v) < 1e15 else v),
         "unit": str(unit), "better": better, "kind": kind, "description": str(description)}
    if error and v is None:
        m["error"] = str(error)[:1000]
    elif error:
        m["error"] = str(error)[:1000]  # value present but with a caveat (kept for the QA agent)
    return m


def write_perf(out_dir: str | os.PathLike, metrics: Iterable[dict], notes: str = "") -> Path:
    """Write ``<out_dir>/perf.json`` atomically and return its path."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": SCHEMA_VERSION, "metrics": list(metrics), "notes": str(notes or "")}
    path = out / "perf.json"
    tmp = out / f".perf.json.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    return path


def percentile(sorted_values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..100) of an already sorted sequence."""
    if not sorted_values:
        return None
    k = max(0, min(len(sorted_values) - 1, math.ceil(q / 100.0 * len(sorted_values)) - 1))
    return sorted_values[k]


def scale_factor(env_var: str = "HARNESS_PERF_SCALE", default: float = 1.0) -> float:
    """Workload scale from the environment (default 1.0; invalid / ≤ 0 → default)."""
    try:
        v = float(os.environ.get(env_var, default))
        return v if v > 0 and math.isfinite(v) else default
    except ValueError:
        return default


# ------------------------------------------------------------------ CLI timing
def time_cli(subject: Subject, args: Sequence[Any] | str | None, stdin: Any = None, repeats: int = 3,
             timeout: float = 120, env: dict | None = None, warmup: int = 0,
             validate: Callable[[RunResult], str | None] | None = None,
             budget_s: float | None = None) -> dict:
    """Run the subject ``repeats`` times and summarise.

    Returns ``{"wall_s": median, "wall_s_all": [...], "peak_rss_kb": max, "ok": bool,
    "error": str|None, "returncode", "runs"}``. ``wall_s``/``peak_rss_kb`` are None
    when not ok. ``stdin`` may be bytes/str or a path (re-opened for every run).
    ``validate(result)`` may return an error string (or raise AssertionError) for
    wrong output — a fast but wrong run is not a valid measurement. Stops early on
    the first failing run, and after a run when ``budget_s`` total seconds are used.
    """
    walls: list[float] = []
    rss: list[int] = []
    error: str | None = None
    rc = None
    spent = 0.0
    for i in range(max(0, warmup)):
        _rewind(stdin)
        subject.run(args, stdin=stdin, timeout=timeout, env=env)
    for i in range(max(1, repeats)):
        _rewind(stdin)
        r = subject.run(args, stdin=stdin, timeout=timeout, env=env)
        rc = r.returncode
        spent += r.duration_s
        if r.timed_out:
            error = f"run {i + 1} timed out after {timeout:g}s"
            break
        if r.returncode != 0:
            error = f"run {i + 1} exited with code {r.returncode}: {r.stderr.strip()[-300:]!r}"
            break
        if validate is not None:
            try:
                problem = validate(r)
            except AssertionError as e:
                problem = str(e) or "validation failed"
            if problem:
                error = f"run {i + 1} produced wrong output: {str(problem)[:500]}"
                break
        walls.append(r.duration_s)
        rss.append(r.peak_rss_kb)
        if budget_s is not None and spent >= budget_s:
            break
    ok = error is None and bool(walls)
    return {"wall_s": statistics.median(walls) if ok else None, "wall_s_all": [round(w, 6) for w in walls],
            "peak_rss_kb": max(rss) if ok and rss else None, "ok": ok, "error": error,
            "returncode": rc, "runs": len(walls)}


def _rewind(stdin: Any) -> None:
    if stdin is not None and hasattr(stdin, "seek") and not isinstance(stdin, (bytes, str, os.PathLike)):
        try:
            stdin.seek(0)
        except (OSError, ValueError):
            pass


# ------------------------------------------------------------------ HTTP load
def load_processes(concurrency: int) -> int:
    """Client processes for one ``http_load``: $HARNESS_LOAD_PROCESSES, or a quarter of the
    CPUs (at most 8), so that two loads at once still leave half the machine to the subject."""
    try:
        n = int(os.environ.get("HARNESS_LOAD_PROCESSES") or 0)
    except ValueError:
        n = 0
    return max(1, min(concurrency, n if n > 0 else min(8, (os.cpu_count() or 1) // 4)))


class _LoadConnection:
    """A minimal keep-alive HTTP/1.1 client. ``http.client`` costs the load client about four
    times as much CPU per request, which would hide the differences between fast servers."""

    def __init__(self, host: str, port: int, timeout: float):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.host = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        self.buf = b""

    def request(self, method: str, path: str, body: bytes | None, headers: dict) -> tuple[int, bool]:
        """Send one request and read the whole answer: (status, will the server close?)."""
        head = f"{method} {path} HTTP/1.1\r\nHost: {self.host}\r\nAccept-Encoding: identity\r\n"
        for k, v in headers.items():
            head += f"{k}: {v}\r\n"
        if body is not None or method in ("POST", "PUT", "PATCH"):
            head += f"Content-Length: {len(body or b'')}\r\n"
        self.sock.sendall(head.encode("latin-1") + b"\r\n" + (body or b""))
        while True:
            raw = self._until(b"\r\n\r\n")
            first, _, rest = raw.partition(b"\r\n")
            parts = first.split(None, 2)
            if len(parts) < 2 or not parts[0].startswith(b"HTTP/1.") or not parts[1].isdigit():
                raise ValueError(f"bad status line {first[:80]!r}")
            status = int(parts[1])
            if status >= 200:       # skip 1xx interim answers
                break
        fields: dict[bytes, bytes] = {}
        for line in rest.split(b"\r\n"):
            k, _, v = line.partition(b":")
            fields[k.strip().lower()] = v.strip()
        connection = fields.get(b"connection", b"").lower()
        close = b"close" in connection or (parts[0] == b"HTTP/1.0" and b"keep-alive" not in connection)
        if method == "HEAD" or status in (204, 304):
            pass
        elif b"chunked" in fields.get(b"transfer-encoding", b"").lower():
            while (size := int(self._until(b"\r\n").split(b";")[0], 16)) > 0:
                self._exactly(size + 2)
            while self._until(b"\r\n"):      # trailers
                pass
        elif b"content-length" in fields:
            self._exactly(int(fields[b"content-length"]))
        else:                                 # the body ends with the connection
            close = True
            while self.sock.recv(1 << 16):
                pass
        return status, close

    def _more(self) -> None:
        data = self.sock.recv(1 << 16)
        if not data:
            raise ConnectionError("the server closed the connection")
        self.buf += data

    def _until(self, mark: bytes) -> bytes:
        while (k := self.buf.find(mark)) < 0:
            if len(self.buf) > 1 << 20:
                raise ValueError("response header too long")
            self._more()
        out, self.buf = self.buf[:k], self.buf[k + len(mark):]
        return out

    def _exactly(self, n: int) -> None:
        """Drop the next ``n`` bytes."""
        n -= len(self.buf)
        if n <= 0:
            self.buf = self.buf[len(self.buf) + n:]
            return
        self.buf = b""
        while n > 0:
            data = self.sock.recv(min(n, 1 << 16))
            if not data:
                raise ConnectionError("the server closed the connection")
            n -= len(data)

    def close(self) -> None:
        self.sock.close()


def _drive_forked(drive: Callable, n_threads: int, n_procs: int, limit_s: float) -> tuple[float, list]:
    """``drive`` in ``n_procs`` forked processes that share the request index and the start
    time. Forking (not spawning) lets the workload pass closures. Returns (start, results)."""
    ctx = multiprocessing.get_context("fork")
    index, start = ctx.Value("q", 0), ctx.Value("d", 0.0)

    def set_start() -> None:
        start.value = time.perf_counter()     # CLOCK_MONOTONIC: the same clock in every process

    ready = ctx.Barrier(n_procs, action=set_start)

    def next_index() -> int:
        with index.get_lock():
            i = index.value
            index.value = i + 1
        return i

    def start_at() -> float:
        ready.wait(30)
        return start.value

    def child(conn, threads: int) -> None:
        random.seed()       # not the parent's state: every process must draw its own numbers
        conn.send(drive(threads, next_index, start_at))
        conn.close()

    procs = []
    for k in range(n_procs):
        here, there = ctx.Pipe(duplex=False)
        p = ctx.Process(target=child, args=(there, n_threads // n_procs + (k < n_threads % n_procs)), daemon=True)
        with warnings.catch_warnings():     # the workload may have threads of its own; the child uses none of them
            warnings.simplefilter("ignore", DeprecationWarning)
            p.start()
        there.close()
        procs.append((p, here))
    parts: list = []
    deadline = time.monotonic() + 30 + limit_s
    try:
        for p, here in procs:
            if not here.poll(max(0.0, deadline - time.monotonic())):
                raise RuntimeError("a load client process did not finish in time")
            try:
                parts.extend(here.recv())
            except EOFError:
                raise RuntimeError("a load client process died") from None
    finally:
        for p, here in procs:
            p.join(1)
            if p.is_alive():
                p.kill()
                p.join()
            here.close()
    return start.value, parts


def http_load(srv: Server, method: str, path: str | Callable[[int], str], concurrency: int = 4,
              duration_s: float = 5.0, json: Any = None, body: Any = None, headers: dict | None = None,
              timeout: float = 10.0, ok_status: Iterable[int] | None = None,
              max_requests: int | None = None, rate: float | None = None,
              request: Callable[[int], tuple] | None = None) -> dict:
    """HTTP load from ``concurrency`` threads, each with a keep-alive connection.

    Closed loop (default): each thread sends its next request as soon as the last
    one is answered, for ``duration_s``, so a faster server gets more requests.
    Open loop (``rate`` = requests/s over all threads): request ``i`` is due at
    ``start + i / rate`` whatever the server does, so every subject gets the same
    load. A latency is then measured from the request's due time, not its send
    time, so queueing (in the server or because all threads are busy) counts and
    a slow server cannot hide it (no coordinated omission). Compare latencies of
    different subjects only at the same ``rate``; ``concurrency`` must be large
    enough to keep up (``rate`` x expected latency, with headroom).

    ``path``, ``json`` and ``body`` may be callables ``f(i)`` of a global request
    index (unique payloads). ``request`` (a callable ``f(i) -> (method, path, json, headers)``)
    replaces ``method``, ``path``, ``json``, ``body`` and ``headers`` when those vary per request.
    A request is an error when there is no response or the
    status is not in ``ok_status`` (default 200–399). Latencies are of successful
    requests. Returns ``{"requests", "errors", "rps", "p50_ms", "p95_ms", "p99_ms",
    "max_ms", "mean_ms", "duration_s", "concurrency", "rate", "status_counts",
    "error_samples"}`` (``rate`` is the target rate or None).

    The threads are spread over several forked processes (``load_processes``), so that the
    client is not the bottleneck: one Python process tops out at some 10,000 requests/s.
    The callables therefore run in child processes: they must depend on ``i`` only, and
    changes they make to outside state are lost.
    """
    if rate is not None and rate <= 0:
        raise ValueError("rate must be > 0 requests/s")
    ok_set = set(ok_status) if ok_status is not None else set(range(200, 400))
    host, port = srv.host, srv.port
    base_headers = dict(headers or {})

    def build(i: int) -> tuple[str, str, bytes | None, dict]:
        if request is not None:
            verb, p, payload, extra = request(i)
            hdrs = {**base_headers, **(extra or {})}
            data = None
            if payload is not None:
                data = _json.dumps(payload).encode("utf-8")
                if not any(k.lower() == "content-type" for k in hdrs):
                    hdrs["Content-Type"] = "application/json"
            return verb.upper(), (p if p.startswith("/") else "/" + p), data, hdrs
        p = path(i) if callable(path) else path
        hdrs = dict(base_headers)
        if json is not None:
            payload = json(i) if callable(json) else json
            data = _json.dumps(payload).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif body is not None:
            b = body(i) if callable(body) else body
            data = b.encode("utf-8") if isinstance(b, str) else b
        else:
            data = None
        return method.upper(), (p if p.startswith("/") else "/" + p), data, hdrs

    def worker(next_index: Callable[[], int], start: float, sink: list) -> None:
        conn = None
        lat: list[float] = []
        st: Counter = Counter()
        errs = 0
        n = 0
        local_samples: list[str] = []
        end = start + float(duration_s)
        while time.perf_counter() < end:
            i = next_index()
            if max_requests is not None and i >= max_requests:
                break
            if rate:
                due = start + i / rate
                if due >= end:
                    break
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
            verb, p, data, hdrs = build(i)
            t0 = due if rate else time.perf_counter()
            try:
                if conn is None:
                    conn = _LoadConnection(host, port, timeout)
                status, closing = conn.request(verb, p, data, hdrs)
                dt = time.perf_counter() - t0
                n += 1
                st[status] += 1
                if status in ok_set:
                    lat.append(dt)
                else:
                    errs += 1
                    if len(local_samples) < 3:
                        local_samples.append(f"HTTP {status} for {verb} {p}")
                if closing:
                    conn.close()
                    conn = None
            except (OSError, ValueError) as e:
                n += 1
                errs += 1
                st[0] += 1
                if len(local_samples) < 3:
                    local_samples.append(f"{type(e).__name__}: {e}")
                try:
                    if conn is not None:
                        conn.close()
                except OSError:
                    pass
                conn = None
                time.sleep(0.005)
        if conn is not None:
            conn.close()
        sink.append((lat, st, errs, n, local_samples, time.perf_counter()))    # list.append is atomic

    def drive(n_threads: int, next_index: Callable[[], int], start_at: Callable[[], float]) -> list:
        """Run ``n_threads`` workers in this process and return what each one measured."""
        sink: list = []
        start = start_at()
        threads = [threading.Thread(target=worker, args=(next_index, start, sink), daemon=True)
                   for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(duration_s + timeout + 5)
        return list(sink)

    n_threads = max(1, int(concurrency))
    n_procs = load_processes(n_threads)
    if n_procs == 1:
        t_start = time.perf_counter()
        parts = drive(n_threads, itertools.count().__next__, lambda: t_start)
    else:
        t_start, parts = _drive_forked(drive, n_threads, n_procs, duration_s + timeout + 30)
    lat_all: list[float] = []
    statuses: Counter = Counter()
    errors = total = 0
    samples: list[str] = []
    t_end = t_start
    for lat, st, errs, n, local_samples, ended in parts:
        lat_all.extend(lat)
        statuses.update(st)
        errors += errs
        total += n
        samples.extend(local_samples[: max(0, 5 - len(samples))])
        t_end = max(t_end, ended)
    elapsed = max(1e-9, t_end - t_start)
    lat_all.sort()
    ms = lambda v: None if v is None else round(v * 1000.0, 3)  # noqa: E731
    ok_n = len(lat_all)
    return {
        "requests": total, "errors": errors, "rps": round(ok_n / elapsed, 3),
        "p50_ms": ms(percentile(lat_all, 50)), "p95_ms": ms(percentile(lat_all, 95)),
        "p99_ms": ms(percentile(lat_all, 99)), "max_ms": ms(lat_all[-1] if lat_all else None),
        "mean_ms": ms(sum(lat_all) / ok_n if ok_n else None), "duration_s": round(elapsed, 3),
        "concurrency": int(concurrency), "processes": n_procs, "rate": rate, "status_counts": {str(k): v for k, v in sorted(statuses.items())},
        "error_samples": samples,
    }


# ------------------------------------------------------------------ input generators
_WORD_RE = re.compile(rb"[A-Za-z0-9]+")
_LETTERS = "abcdefghijklmnopqrstuvwxyz"
_ALNUM = _LETTERS + "0123456789"


def _make_vocab(n: int, rng: random.Random) -> list[str]:
    vocab: list[str] = []
    seen: set[str] = set()
    while len(vocab) < n:
        length = 2 + min(12, int(rng.expovariate(1 / 4.0)))
        if rng.random() < 0.05:   # a few alphanumeric / numeric words
            w = "".join(_ALNUM[int(rng.random() * 36)] for _ in range(length))
        else:
            w = "".join(_LETTERS[int(rng.random() * 26)] for _ in range(length))
        if w not in seen:
            seen.add(w)
            vocab.append(w)
    return vocab


_SEPARATORS = [" "] * 14 + ["\n"] * 2 + [", ", ". ", "; ", " - ", "! ", "? ", "\t", " (", ") ", " \u2014 ", "\r\n"]


def generate_text(path: str | os.PathLike, size_bytes: int, vocab_size: int = 50_000, seed: int = 0, *,
                  zipf_s: float = 1.0, mixed_case: bool = True, block_bytes: int = 1 << 20,
                  blocks: int = 16, return_counts: bool = True) -> dict:
    """Write exactly ``size_bytes`` of deterministic word-like text to ``path``.

    Words come from a vocabulary of ``vocab_size`` distinct ASCII words (mostly
    letters, ~5% alphanumeric) with a Zipf(``zipf_s``) distribution, ~10% of
    occurrences capitalised/upper-cased, separated by spaces, punctuation, tabs,
    CRLF/LF and an occasional UTF-8 em dash. ``blocks`` distinct blocks of
    ``block_bytes`` are generated and written in pseudo-random order (fast:
    disk speed), each ending in a separator. Deterministic for a given
    (size_bytes, vocab_size, seed, options) on any CPython ≥ 3.11.

    Returns ``{"path", "bytes", "words", "unique_words", "counts"}`` where
    ``counts`` (lower-cased word → count of ``[A-Za-z0-9]+`` runs) is exact.
    """
    rng = random.Random(seed)
    vocab = _make_vocab(max(1, vocab_size), rng)
    cum: list[float] = list(itertools.accumulate(1.0 / (i + 1) ** zipf_s for i in range(len(vocab))))
    avg = 7.5
    per_block = max(16, int(block_bytes / avg))
    block_data: list[bytes] = []
    block_counts: list[Counter] = []
    nblocks = max(1, min(blocks, -(-int(size_bytes) // block_bytes)))
    for _ in range(nblocks):
        words = rng.choices(vocab, cum_weights=cum, k=per_block)
        if mixed_case:
            n_mod = per_block // 10
            for j in rng.sample(range(per_block), n_mod):
                w = words[j]
                words[j] = w.upper() if rng.random() < 0.3 else w.capitalize()
        seps = rng.choices(_SEPARATORS, k=per_block)
        text = "".join(itertools.chain.from_iterable(zip(words, seps)))
        data = text.encode("utf-8")
        if len(data) > block_bytes:
            cut = _last_sep(data, block_bytes)
            data = data[:cut]
        if not data.endswith(b"\n"):
            data += b"\n"
        block_data.append(data)
        block_counts.append(Counter(m.lower() for m in _WORD_RE.findall(data)) if return_counts else Counter())
    total = Counter()
    written = 0
    uses = [0] * len(block_data)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        while written < size_bytes:
            remaining = size_bytes - written
            k = int(rng.random() * len(block_data))
            data = block_data[k]
            if len(data) <= remaining:
                f.write(data)
                written += len(data)
                uses[k] += 1
            else:
                cut = _last_sep(data, remaining)
                part = data[:cut] + b" " * (remaining - cut)
                f.write(part)
                written += len(part)
                if return_counts:
                    total.update(m.lower() for m in _WORD_RE.findall(part))
    if return_counts:
        for k, n in enumerate(uses):
            if n:
                for w, c in block_counts[k].items():
                    total[w] += c * n
    counts = {w.decode("ascii"): c for w, c in total.items()} if return_counts else {}
    return {"path": p, "bytes": written, "words": sum(counts.values()) if return_counts else None,
            "unique_words": len(counts) if return_counts else None, "counts": counts}


def _last_sep(data: bytes, limit: int) -> int:
    """Largest cut position ≤ limit that does not split a word (0 if none)."""
    i = min(limit, len(data))
    while i > 0 and data[i - 1:i].isalnum():   # bytes.isalnum() is ASCII-only
        i -= 1
    # never cut inside a multi-byte UTF-8 sequence
    while 0 < i < len(data) and 0x80 <= data[i] < 0xC0:
        i -= 1
    return i


def write_repeated(path: str | os.PathLike, size_bytes: int, unit: bytes | str = b"lorem ") -> dict:
    """Write ``unit`` repeated to exactly ``size_bytes`` (last copy truncated at a separator,
    padded with spaces). Returns ``{"path", "bytes", "copies"}`` (copies = whole units written)."""
    u = unit.encode("utf-8") if isinstance(unit, str) else bytes(unit)
    if not u:
        raise ValueError("unit must not be empty")
    chunk = u * max(1, (1 << 20) // len(u))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with open(p, "wb") as f:
        while written + len(chunk) <= size_bytes:
            f.write(chunk)
            written += len(chunk)
        rest = size_bytes - written
        whole = rest // len(u)
        f.write(u * whole)
        f.write(b" " * (rest - whole * len(u)))
    return {"path": p, "bytes": size_bytes, "copies": written // len(u) + whole}


def unique_word(i: int) -> str:
    """Distinct lower-case letters-only word for every i < 2**32 (bijective scramble)."""
    x = (i * 2654435761 + 0x9E3779B9) & 0xFFFFFFFF
    out = []
    for _ in range(7):
        x, r = divmod(x, 26)
        out.append(_LETTERS[r])
    return "".join(out)


def generate_unique_words(path: str | os.PathLike, count: int, words_per_line: int = 10) -> dict:
    """Write ``count`` distinct 7-letter words, each exactly once (deterministic).
    Returns ``{"path", "bytes", "words"}``. Every word occurs once, so a correct
    word counter prints ``count`` lines, all with count 1, in ascending word order."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with open(p, "wb") as f:
        for start in range(0, count, 100_000):
            words = [unique_word(i) for i in range(start, min(count, start + 100_000))]
            lines = [" ".join(words[j:j + words_per_line]) for j in range(0, len(words), words_per_line)]
            data = ("\n".join(lines) + "\n").encode("ascii")
            f.write(data)
            size += len(data)
    return {"path": p, "bytes": size, "words": count}


# ------------------------------------------------------------------ perf main
class PerfContext:
    """Passed to the workload function by :func:`run_perf_main`."""

    def __init__(self, subject: Subject, out_dir: Path, tmpdir: Path, scale: float):
        self.subject = subject
        self.out_dir = out_dir
        self.tmpdir = tmpdir
        self.scale = scale
        self.metrics: list[dict] = []
        self.notes: list[str] = []
        self.details: dict[str, Any] = {}
        self._declared: dict[str, dict] = {}
        self.t0 = time.monotonic()

    def log(self, msg: Any) -> None:
        line = f"[perf {time.monotonic() - self.t0:7.1f}s] {msg}"
        print(line, file=sys.stderr, flush=True)

    def note(self, text: str) -> None:
        self.notes.append(str(text))
        self.flush()

    def declare(self, name: str, unit: str, better: str, kind: str, description: str = "") -> None:
        """Announce a metric up-front: if the workload never sets it (crash, abort),
        it is still reported, with value null and an error."""
        self._declared[name] = metric(name, None, unit, better, kind, description, error="not measured")

    def set(self, name: str, value: float | None, error: str | None = None, **overrides) -> dict:
        """Set a declared metric (``overrides`` may change unit/description/...)."""
        base = dict(self._declared.get(name) or {})
        if not base and not overrides:
            raise KeyError(f"metric {name!r} was not declared; use add() or declare() first")
        spec = {k: base.get(k) for k in ("unit", "better", "kind", "description")}
        spec.update({k: v for k, v in overrides.items() if k in spec})
        m = metric(name, value, spec["unit"], spec["better"], spec["kind"], spec.get("description") or "", error)
        return self.add(m)

    def add(self, m: dict) -> dict:
        """Add (or replace by name) a metric dict made with :func:`metric`; perf.json is rewritten."""
        self.metrics = [x for x in self.metrics if x.get("name") != m.get("name")]
        self.metrics.append(m)
        self.flush()
        return m

    def all_metrics(self) -> list[dict]:
        have = {m["name"] for m in self.metrics}
        missing = [dict(m) for n, m in self._declared.items() if n not in have]
        order = list(self._declared)
        allm = self.metrics + missing
        return sorted(allm, key=lambda m: order.index(m["name"]) if m["name"] in order else len(order))

    def flush(self) -> None:
        try:
            write_perf(self.out_dir, self.all_metrics(), "\n".join(self.notes))
        except OSError:
            pass


def _on_term(signum, frame):
    raise KeyboardInterrupt(f"signal {signum}")


def run_perf_main(fn: Callable[[PerfContext], Any], argv: list[str] | None = None) -> int:
    """Entry point for perf scripts. ``argv``: ``<subject_dir> <out_dir>`` (or
    ``--subject DIR --out DIR``). Calls ``fn(ctx)``; ``fn`` may return a list of
    metric dicts. Catches everything (incl. SIGTERM/SIGINT): perf.json is always
    written, missing declared metrics get ``value: null`` + error, a crash is
    described in ``notes``. Extra details set in ``ctx.details`` go to
    ``perf_details.json``. Returns 0 (to be used as the process exit code)."""
    ap = argparse.ArgumentParser(description="harness perf runner")
    ap.add_argument("subject_pos", nargs="?")
    ap.add_argument("out_pos", nargs="?")
    ap.add_argument("--subject")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    subject_dir = a.subject or a.subject_pos
    out_dir = a.out or a.out_pos
    if not subject_dir or not out_dir:
        ap.error("usage: <subject_dir> <out_dir>")
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="harness-perf-"))
    old_handler = None
    try:
        old_handler = signal.signal(signal.SIGTERM, _on_term)
    except (ValueError, OSError):
        pass
    ctx = PerfContext(Subject(subject_dir), out, tmp, scale_factor())
    ctx.notes.append(f"scale={ctx.scale:g} (HARNESS_PERF_SCALE)")
    try:
        ret = fn(ctx)
        if isinstance(ret, list):
            for m in ret:
                if isinstance(m, dict) and "name" in m:
                    ctx.add(m)
    except BaseException as e:  # noqa: BLE001 - perf.json must always be written
        ctx.notes.append(f"perf workload aborted: {type(e).__name__}: {e}\n"
                         + "".join(traceback.format_exception(type(e), e, e.__traceback__))[-1500:])
        for m in ctx._declared.values():
            if m.get("error") == "not measured":
                m["error"] = f"not measured (workload aborted: {type(e).__name__}: {e})"[:1000]
    finally:
        try:
            from .subject import kill_all_live
            kill_all_live()
        except Exception:
            pass
        ctx.notes.append(f"total perf time {time.monotonic() - ctx.t0:.1f}s")
        ctx.flush()
        if ctx.details:
            try:
                with open(out / "perf_details.json", "w", encoding="utf-8") as f:
                    _json.dump(ctx.details, f, indent=2, default=str)
                    f.write("\n")
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
        if old_handler is not None:
            try:
                signal.signal(signal.SIGTERM, old_handler)
            except (ValueError, OSError):
                pass
    return 0
