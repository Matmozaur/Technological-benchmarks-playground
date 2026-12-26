"""Reference implementation of specs/log-analyzer (test fixture, not shown to builders)."""
import json
import re
import sys

LINE = re.compile(rb"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z ([0-9A-Fa-f:.]+) ([A-Z]+) (/[!-~]*) (\d{3}) (\d{1,12}) (\d{1,9})")
DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


class Usage(Exception):
    pass


def valid_time(y, mo, d, h, mi, s):
    if not (1970 <= y <= 9999 and 1 <= mo <= 12 and h <= 23 and mi <= 59 and s <= 59):
        return False
    leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
    return 1 <= d <= DAYS[mo - 1] + (1 if mo == 2 and leap else 0)


def parse_args(argv):
    if not argv or argv[0] not in ("summary", "top"):
        raise Usage("expected subcommand 'summary' or 'top'")
    cmd, opts, files = argv[0], {"format": "text", "by": "path", "limit": "10"}, []
    allowed = {"format"} | ({"by", "limit"} if cmd == "top" else set())
    it = iter(argv[1:])
    for a in it:
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name not in allowed:
                raise Usage(f"unknown option for {cmd}: --{name}")
            if not eq:
                val = next(it, None)
                if val is None:
                    raise Usage(f"--{name} needs a value")
            opts[name] = val
        elif a.startswith("-") and a != "-":
            raise Usage(f"unknown option {a}")
        else:
            files.append(a)
    if opts["format"] not in ("text", "json"):
        raise Usage("--format must be text or json")
    if opts["by"] not in ("ip", "path", "status"):
        raise Usage("--by must be ip, path or status")
    if not re.fullmatch(r"[0-9]+", opts["limit"]) or int(opts["limit"]) < 1:
        raise Usage("--limit must be an integer >= 1")
    return cmd, opts, files or ["-"]


def lines(files):
    for f in files:
        if f == "-":
            yield from sys.stdin.buffer
        else:
            with open(f, "rb") as fh:
                yield from fh


def main(argv):
    try:
        cmd, opts, files = parse_args(argv)
        for f in files:
            if f != "-":
                open(f, "rb").close()
    except Usage as e:
        print(f"log-analyzer: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"log-analyzer: cannot read file: {e.strerror}", file=sys.stderr)
        return 1
    requests = malformed = total = 0
    ips, keys, durations = set(), {}, {}
    status = {c: 0 for c in "12345"}
    field = {"ip": 7, "path": 9, "status": 10}[opts["by"]]
    try:
        for raw in lines(files):
            line = raw[:-1] if raw.endswith(b"\n") else raw
            if line.endswith(b"\r"):
                line = line[:-1]
            if not line:
                continue
            m = LINE.fullmatch(line)
            if not m or not valid_time(*(int(m.group(i)) for i in range(1, 7))) or not 100 <= int(m.group(10)) <= 599:
                malformed += 1
                continue
            requests += 1
            if cmd == "summary":
                ips.add(m.group(7))
                total += int(m.group(11))
                status[chr(m.group(10)[0])] += 1
                d = int(m.group(12))
                durations[d] = durations.get(d, 0) + 1
            else:
                k = m.group(field)
                keys[k] = keys.get(k, 0) + 1
    except OSError as e:
        print(f"log-analyzer: read error: {e.strerror}", file=sys.stderr)
        return 1
    out = sys.stdout
    if cmd == "summary":
        pct = {}
        ordered = sorted(durations.items())
        for k in (50, 90, 99):
            rank, seen = -(-k * requests // 100), 0
            pct[k] = None
            for v, n in ordered:
                seen += n
                if seen >= rank:
                    pct[k] = v
                    break
        if opts["format"] == "json":
            json.dump({"requests": requests, "malformed": malformed, "unique_ips": len(ips), "total_bytes": total,
                       "status": {f"{c}xx": status[c] for c in "12345"},
                       "p50_ms": pct[50], "p90_ms": pct[90], "p99_ms": pct[99]}, out)
            out.write("\n")
        else:
            rows = [("requests", requests), ("malformed", malformed), ("unique_ips", len(ips)), ("total_bytes", total)]
            rows += [(f"status_{c}xx", status[c]) for c in "12345"]
            rows += [(f"p{k}_ms", "-" if pct[k] is None else pct[k]) for k in (50, 90, 99)]
            out.write("".join(f"{k}: {v}\n" for k, v in rows))
    else:
        top = sorted(keys.items(), key=lambda kv: (-kv[1], kv[0]))[: int(opts["limit"])]
        if opts["format"] == "json":
            json.dump([{"key": k.decode("ascii"), "count": n} for k, n in top], out)
            out.write("\n")
        else:
            out.write("".join(f"{n}\t{k.decode('ascii')}\n" for k, n in top))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:
        sys.exit(0)
