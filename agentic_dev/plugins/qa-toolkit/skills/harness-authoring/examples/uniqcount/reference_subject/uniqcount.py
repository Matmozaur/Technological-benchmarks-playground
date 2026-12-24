"""Reference implementation of examples/uniqcount/SPEC.md, written by QA from the spec only.

Its purpose is to self-check the harness: every acceptance test must pass against it, and every
perf metric must be measured. It is never shown to builders and never graded.
"""
import json
import sys
from collections import Counter


def usage(msg: str) -> None:
    sys.stderr.write(f"uniqcount: {msg}\n")
    sys.exit(2)


def parse(argv: list[str]) -> tuple[bool, int, str, str | None]:
    ignore_case, min_count, fmt, files = False, 1, "text", []
    i = 0
    while i < len(argv):
        a = argv[i]
        name, eq, val = a.partition("=")
        if a == "--ignore-case":
            ignore_case = True
        elif name in ("--min-count", "--format") and a.startswith("--"):
            if not eq:
                i += 1
                if i >= len(argv):
                    usage(f"{name} needs a value")
                val = argv[i]
            if name == "--format":
                if val not in ("text", "json"):
                    usage(f"unknown format {val!r}")
                fmt = val
            else:
                if not val.isascii() or not val.isdigit() or int(val) < 1:
                    usage(f"--min-count must be an integer >= 1, got {val!r}")
                min_count = int(val)
        elif a.startswith("-") and a != "-":
            usage(f"unknown option {a}")
        else:
            files.append(a)
        i += 1
    if len(files) > 1:
        usage("at most one FILE")
    return ignore_case, min_count, fmt, (files[0] if files else None)


def main() -> int:
    ignore_case, min_count, fmt, path = parse(sys.argv[1:])
    try:
        src = sys.stdin.buffer if path in (None, "-") else open(path, "rb")
    except OSError as e:
        sys.stderr.write(f"uniqcount: cannot read {path}: {e.strerror}\n")
        return 1
    counts: Counter = Counter()
    try:
        for line in src:  # streams: memory grows with distinct lines only
            if line.endswith(b"\n"):
                line = line[:-1]
            counts[line.lower() if ignore_case else line] += 1
    except OSError as e:
        sys.stderr.write(f"uniqcount: cannot read {path}: {e.strerror}\n")
        return 1
    rows = sorted(((c, l) for l, c in counts.items() if c >= min_count), key=lambda t: (-t[0], t[1]))
    out = sys.stdout.buffer
    try:
        if fmt == "json":
            doc = {"total_lines": sum(counts.values()), "distinct_lines": len(counts),
                   "lines": [{"line": l.decode("utf-8", "replace"), "count": c} for c, l in rows]}
            out.write(json.dumps(doc).encode() + b"\n")
        else:
            for c, l in rows:
                out.write(b"%d\t%s\n" % (c, l))
        out.flush()
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
