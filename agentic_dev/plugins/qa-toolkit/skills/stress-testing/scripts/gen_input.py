#!/usr/bin/env python3
"""Deterministic generator of large test inputs, streamed to a file (or stdout).

Stdlib only. Same arguments => byte-identical output (check with --sha256). Sizes use
binary units: 64k, 200M, 1G, 1.5GiB (k/K/KiB = 1024 bytes ...).

    python3 gen_input.py --kind words --size 200M --unique-words 50000 --seed 1 --out /tmp/qa/w200.txt --stats
    python3 gen_input.py --kind words --size 64M --unique-words 2000000 --out /tmp/qa/many_unique.txt
    python3 gen_input.py --kind repeat --token hello --size 1G --out /tmp/qa/one_word.txt
    python3 gen_input.py --kind token --size 50M --out /tmp/qa/huge_word.txt      # one word, no separators
    python3 gen_input.py --kind log   --size 100M --malformed-rate 0.01 --out /tmp/qa/app.log
    python3 gen_input.py --kind jsonl --size 100M --out /tmp/qa/events.jsonl
    python3 gen_input.py --kind csv   --size 50M --out /tmp/qa/data.csv
    python3 gen_input.py --kind binary --size 10M --out /tmp/qa/random.bin
    python3 gen_input.py --kind words --size 1M --out - | bash subject/scripts/run.sh

Kinds
  words   lines of [a-z0-9] words separated by spaces/punctuation. With --unique-words N every
          vocabulary word appears at least once (so the exact unique count is N), then words follow
          a Zipf distribution (--zipf S, 0 = uniform). --case lower|mixed|upper (mixed = Title/UPPER
          variants of the same words). --stats reports total_words, unique_words and the top-10 counts
          exactly (lower-cased), so you can verify a subject's output on a 200 MB input.
  repeat  --token repeated with --sep (default " ", newline every 16 tokens)
  token   a single [A-Za-z0-9] token of exactly --size bytes, no separators, no newline
  log     `<ISO-8601 ts> <LEVEL> [svc-N] <METHOD> <path> status=<n> latency_ms=<n> user=u<n> msg="..."`
  jsonl   one JSON object per line: id, ts, user, action, amount, tags, meta{ip, ua}
  csv     header + rows id,name,category,price,quantity,timestamp,comment (RFC 4180 quoting)
  binary  uniformly random bytes
--malformed-rate R (log/jsonl/csv): fraction of lines replaced by truncated/garbage/invalid-UTF-8 lines.

Import it, too:  sys.path.insert(0, DIR); import gen_input; gen_input.generate(path, "words", 10<<20, seed=3)
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import random
import re
import sys
from collections import Counter

ALPHA = "abcdefghijklmnopqrstuvwxyz0123456789"
BLOCK = 1 << 20


def parse_size(text: str | int) -> int:
    if isinstance(text, int):
        return text
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmgt]?)(?:i?b)?\s*", text, re.I)
    if not m:
        raise ValueError(f"bad size: {text!r}")
    mult = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}[m.group(2).lower()]
    return int(float(m.group(1)) * mult)


def vocabulary(n: int, seed: int) -> list[str]:
    """n distinct words, deterministic. Bijection i -> (a*i + b) mod p, base-36 encoded, >= 3 chars."""
    p = 2_147_483_647  # prime > any sane n
    rng = random.Random(f"vocab:{seed}")
    a, b = rng.randrange(1, p), rng.randrange(p)
    out = []
    for i in range(n):
        v = (a * i + b) % p + 1296  # >= 36**2 -> at least 3 chars
        s = []
        while v:
            v, r = divmod(v, 36)
            s.append(ALPHA[r])
        out.append("".join(s))
    return out


def _case(rng: random.Random, w: str, mode: str) -> str:
    if mode == "lower":
        return w
    if mode == "upper":
        return w.upper()
    r = rng.random()
    return w if r < 0.6 else w.capitalize() if r < 0.85 else w.upper()


def _words_blocks(rng: random.Random, vocab: list[str], zipf: float, pool: int, case: str):
    if zipf > 0:
        weights = [1.0 / (k ** zipf) for k in range(1, len(vocab) + 1)]
        cum = list(itertools.accumulate(weights))
    else:
        cum = None
    seps = [" "] * 12 + [", ", ". ", "; ", " - ", "! ", "? ", "\t", " (", ") "]
    blocks = []
    for _ in range(pool):
        parts: list[str] = []
        counts: Counter = Counter()
        size = 0
        while size < BLOCK:
            words = rng.choices(vocab, cum_weights=cum, k=4096)
            counts.update(words)
            for j, w in enumerate(words):
                tok = _case(rng, w, case)
                sep = "\n" if j % 14 == 13 else rng.choice(seps)
                parts.append(tok + sep)
                size += len(tok) + len(sep)
        text = "".join(parts)
        if not text.endswith("\n"):
            text += "\n"
        blocks.append((text.encode(), counts))
    return blocks


def generate(out: str, kind: str = "words", size: int | str = "10M", seed: int = 1, *, unique_words: int = 10000,
             zipf: float = 1.07, case: str = "lower", token: str = "hello", sep: str = " ",
             malformed_rate: float = 0.0, block_pool: int = 16, stats: bool = False, sha256: bool = False) -> dict:
    """Write the input to `out` ("-" = stdout). Returns a stats dict."""
    size = parse_size(size)
    rng = random.Random(f"{kind}:{seed}")
    fh = sys.stdout.buffer if out == "-" else open(out, "wb")
    digest = hashlib.sha256() if sha256 else None
    written = 0
    lines = 0
    info: dict = {"kind": kind, "seed": seed, "target_bytes": size}

    def emit(data: bytes) -> bool:
        """Write data, cut at the last newline that fits; False when the target is reached."""
        nonlocal written, lines
        room = size - written
        if room <= 0:
            return False
        if len(data) > room:
            cut = data.rfind(b"\n", 0, room)
            if cut < 0:
                return False
            data = data[:cut + 1]
            fh.write(data)
            if digest:
                digest.update(data)
            written += len(data)
            lines += data.count(b"\n")
            return False
        fh.write(data)
        if digest:
            digest.update(data)
        written += len(data)
        lines += data.count(b"\n")
        return True

    try:
        if kind == "words":
            vocab = vocabulary(unique_words, seed)
            total = Counter() if stats else None
            # 1) every vocabulary word once (shuffled), 16 per line
            order = vocab[:]
            rng.shuffle(order)
            complete = True
            for i in range(0, len(order), 4096):
                chunk = order[i:i + 4096]
                text = "\n".join(" ".join(_case(rng, w, case) for w in chunk[j:j + 16]) for j in range(0, len(chunk), 16)) + "\n"
                data = text.encode()
                if not emit(data):
                    complete = False
                    break
                if total is not None:
                    total.update(chunk)
            if not complete:
                info["warning"] = "size too small to hold every vocabulary word once; unique count is lower"
                stats = False
                total = None
            # 2) Zipf-distributed blocks
            if complete and written < size:
                blocks = _words_blocks(rng, vocab, zipf, max(1, block_pool), case)
                while True:
                    data, counts = blocks[rng.randrange(len(blocks))]
                    room = size - written
                    if len(data) <= room:
                        emit(data)
                        if total is not None:
                            total.update(counts)
                        continue
                    cut = data.rfind(b"\n", 0, room)
                    if cut >= 0:
                        part = data[:cut + 1]
                        emit(part)
                        if total is not None:
                            total.update(w.lower() for w in re.findall(r"[A-Za-z0-9]+", part.decode()))
                    break
            info["unique_words_vocabulary"] = unique_words
            if total is not None:
                info["total_words"] = sum(total.values())
                info["unique_words"] = len(total)
                info["top10"] = sorted(total.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
        elif kind == "repeat":
            unit = (sep.join([token] * 16) + "\n").encode()
            data = unit * max(1, BLOCK // len(unit))
            while emit(data):
                pass
            info["token"] = token
        elif kind == "token":
            pat = (ALPHA + ALPHA.upper()).encode()
            data = (pat * (BLOCK // len(pat) + 1))[:BLOCK]
            while written < size:
                n = min(len(data), size - written)
                fh.write(data[:n])
                if digest:
                    digest.update(data[:n])
                written += n
        elif kind == "binary":
            while written < size:
                n = min(BLOCK, size - written)
                data = rng.randbytes(n)
                fh.write(data)
                if digest:
                    digest.update(data)
                written += n
        elif kind in ("log", "jsonl", "csv"):
            gen = {"log": _log_line, "jsonl": _jsonl_line, "csv": _csv_line}[kind]
            if kind == "csv":
                emit(b"id,name,category,price,quantity,timestamp,comment\n")
            n = 0
            buf: list[bytes] = []
            bsize = 0
            ok = True
            while ok:
                if malformed_rate and rng.random() < malformed_rate:
                    line = _malformed(rng, gen(rng, n))
                else:
                    line = gen(rng, n)
                n += 1
                buf.append(line)
                bsize += len(line)
                if bsize >= BLOCK:
                    ok = emit(b"".join(buf))
                    buf, bsize = [], 0
            if buf and written < size:
                emit(b"".join(buf))
            info["records_generated"] = n
        else:
            raise ValueError(f"unknown kind {kind!r}")
    finally:
        fh.flush()
        if out != "-":
            fh.close()
    info.update(path=out, bytes=written, lines=lines)
    if digest:
        info["sha256"] = digest.hexdigest()
    return info


_LEVELS = ["INFO"] * 80 + ["WARN"] * 12 + ["ERROR"] * 5 + ["DEBUG"] * 3
_METHODS = ["GET"] * 6 + ["POST"] * 2 + ["PUT", "DELETE"]
_PATHS = ["/api/v1/items", "/api/v1/items/{id}", "/api/v1/users/{id}", "/health", "/api/v1/search", "/login"]
_MSGS = ["request completed", "cache miss", "slow query", "user not found", "retrying upstream", "token expired"]


def _ts(n: int) -> str:
    s = 1767225600 + n // 20  # 2026-01-01T00:00:00Z, 20 lines per second
    ms = (n % 20) * 50
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    mi, s = divmod(s, 60)
    days = d - 20454  # days since 2026-01-01
    month, day = divmod(days, 28)  # simplified calendar: 28-day months, still monotonic
    return f"2026-{1 + month % 12:02d}-{1 + day:02d}T{h:02d}:{mi:02d}:{s:02d}.{ms:03d}Z"


def _log_line(rng: random.Random, n: int) -> bytes:
    path = rng.choice(_PATHS).replace("{id}", str(rng.randrange(1, 100000)))
    status = rng.choices([200, 201, 204, 400, 401, 404, 500, 503], [70, 8, 4, 5, 3, 6, 3, 1])[0]
    return (f"{_ts(n)} {rng.choice(_LEVELS)} [svc-{rng.randrange(8)}] {rng.choice(_METHODS)} {path} "
            f"status={status} latency_ms={int(rng.expovariate(1 / 40))} user=u{rng.randrange(5000)} "
            f"msg=\"{rng.choice(_MSGS)}\"\n").encode()


def _jsonl_line(rng: random.Random, n: int) -> bytes:
    obj = {"id": n, "ts": _ts(n), "user": f"u{rng.randrange(5000)}",
           "action": rng.choice(["view", "click", "buy", "refund", "login", "logout"]),
           "amount": round(rng.uniform(0, 500), 2), "tags": rng.sample(["a", "b", "c", "d", "e", "f"], rng.randrange(4)),
           "meta": {"ip": f"10.{rng.randrange(256)}.{rng.randrange(256)}.{rng.randrange(256)}",
                    "ua": rng.choice(["curl/8.0", "Mozilla/5.0", "python-requests/2.32"])}}
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def _csv_line(rng: random.Random, n: int) -> bytes:
    name = rng.choice(["widget", "gadget", "doohickey", "thing, large", 'the "best" one'])
    name = '"' + name.replace('"', '""') + '"' if ("," in name or '"' in name) else name
    comment = rng.choice(["", "ok", "needs review", "multi word comment", "comma, inside"])
    comment = f'"{comment}"' if "," in comment else comment
    return (f"{n},{name},{rng.choice(['tools', 'toys', 'food'])},{rng.uniform(0.5, 999):.2f},"
            f"{rng.randrange(1000)},{_ts(n)},{comment}\n").encode()


def _malformed(rng: random.Random, line: bytes) -> bytes:
    r = rng.randrange(5)
    if r == 0:
        return line[: max(1, len(line) // 2)] + b"\n"  # truncated
    if r == 1:
        return b"\xff\xfe\xc3\x28" + line  # invalid UTF-8
    if r == 2:
        return line.replace(b" ", b"\x00", 1)  # NUL
    if r == 3:
        return b"\n"  # empty line
    return rng.randbytes(rng.randrange(1, 80)).replace(b"\n", b"") + b"\n"  # garbage


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", default="words", choices=["words", "repeat", "token", "log", "jsonl", "csv", "binary"])
    ap.add_argument("--size", required=True, help="target size, e.g. 200M (binary units)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", required=True, help="output file, or - for stdout")
    ap.add_argument("--unique-words", type=int, default=10000)
    ap.add_argument("--zipf", type=float, default=1.07, help="Zipf exponent for words (0 = uniform)")
    ap.add_argument("--case", choices=["lower", "mixed", "upper"], default="lower")
    ap.add_argument("--token", default="hello")
    ap.add_argument("--sep", default=" ")
    ap.add_argument("--malformed-rate", type=float, default=0.0)
    ap.add_argument("--block-pool", type=int, default=16, help="distinct 1 MiB word blocks to sample from")
    ap.add_argument("--stats", action="store_true", help="words: exact total/unique/top10 counts")
    ap.add_argument("--sha256", action="store_true")
    a = ap.parse_args(argv)
    info = generate(a.out, a.kind, a.size, a.seed, unique_words=a.unique_words, zipf=a.zipf, case=a.case,
                    token=a.token, sep=a.sep, malformed_rate=a.malformed_rate, block_pool=a.block_pool,
                    stats=a.stats, sha256=a.sha256)
    print(json.dumps(info), file=sys.stderr if a.out == "-" else sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
