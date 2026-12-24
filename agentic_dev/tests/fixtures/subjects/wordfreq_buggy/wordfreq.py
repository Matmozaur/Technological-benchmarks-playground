#!/usr/bin/env python3
"""wordfreq — DELIBERATELY BUGGY copy of the reference implementation (test fixture).

Bugs: ties are kept in first-seen order instead of word order; usage errors
exit with code 1 instead of 2.

Streams its input in 1 MiB chunks; memory grows with the number of unique words.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter

ALNUM = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
WORD = re.compile(rb"[a-z0-9]+")
CHUNK = 1 << 20
PROG = "wordfreq"


class UsageError(Exception):
    pass


def parse_args(argv: list[str]) -> dict:
    opts = {"top": None, "min_length": 1, "format": "text", "file": None}
    files: list[str] = []
    i = 0
    only_files = False
    while i < len(argv):
        a = argv[i]
        i += 1
        if only_files or a == "-" or not a.startswith("-"):
            files.append(a)
            continue
        if a == "--":
            only_files = True
            continue
        name, eq, value = a.partition("=")
        if name not in ("--top", "--min-length", "--format"):
            raise UsageError(f"unknown option {a!r}")
        if not eq:
            if i >= len(argv):
                raise UsageError(f"option {name} requires a value")
            value = argv[i]
            i += 1
        if name == "--format":
            if value not in ("text", "json"):
                raise UsageError(f"unknown format {value!r} (expected text or json)")
            opts["format"] = value
        else:
            if not re.fullmatch(r"[0-9]+", value) or int(value) < 1:
                raise UsageError(f"{name} expects an integer >= 1, got {value!r}")
            opts["top" if name == "--top" else "min_length"] = int(value)
    if len(files) > 1:
        raise UsageError("at most one FILE may be given")
    opts["file"] = files[0] if files else None
    return opts


def count_stream(stream) -> Counter:
    counts: Counter = Counter()
    carry = b""
    while True:
        chunk = stream.read(CHUNK)
        if not chunk:
            break
        data = carry + chunk if carry else chunk
        head = data.rstrip(ALNUM)            # a word may continue in the next chunk
        carry = data[len(head):]
        if head:
            counts.update(WORD.findall(head.lower()))
    if carry:
        counts.update(WORD.findall(carry.lower()))
    return counts


def main(argv: list[str]) -> int:
    try:
        opts = parse_args(argv)
    except UsageError as e:
        print(f"{PROG}: {e}", file=sys.stderr)
        return 1                                 # BUG: should be 2
    path = opts["file"]
    try:
        if path is None or path == "-":
            counts = count_stream(sys.stdin.buffer)
        else:
            with open(path, "rb") as f:
                counts = count_stream(f)
    except OSError as e:
        print(f"{PROG}: cannot read {path!r}: {e.strerror or e}", file=sys.stderr)
        return 1
    min_len = opts["min_length"]
    items = [(w, c) for w, c in counts.items() if len(w) >= min_len]
    total = sum(c for _, c in items)
    items.sort(key=lambda wc: -wc[1])        # BUG: ties keep first-seen order
    unique = len(items)
    if opts["top"] is not None:
        items = items[: opts["top"]]
    out = sys.stdout.buffer
    if opts["format"] == "json":
        doc = {"total_words": total, "unique_words": unique,
               "top": [{"word": w.decode("ascii"), "count": c} for w, c in items]}
        out.write(json.dumps(doc).encode("ascii") + b"\n")
    else:
        out.write(b"".join(b"%d\t%s\n" % (c, w) for w, c in items))
    out.flush()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:
        sys.exit(0)
