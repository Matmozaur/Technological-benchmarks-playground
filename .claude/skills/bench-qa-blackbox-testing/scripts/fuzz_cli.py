#!/usr/bin/env python3
"""Mutational / random fuzzer for a command-line program's stdin, input file and arguments.

Stdlib only. Deterministic for a given --seed (case i is generated from Random("<seed>:<i>")).

    # stdin fuzzing, exit codes 0/1/2 are legitimate, 2 minutes, 4 parallel jobs
    python3 fuzz_cli.py --out-dir evidence/adversarial-tester/fuzz --ok-exit 0,1,2 \
        --time-budget 120 --seed-dir spec_assets -- bash /tmp/qa/adv/subject/scripts/run.sh

    # input passed as a FILE argument ({input}); also fuzz options from a pool; place them at {args}
    python3 fuzz_cli.py --out-dir evidence/adversarial-tester/fuzz-args --ok-exit 0,1,2 \
        --arg-pool='--top,--min-length,--format,--format=json' --empty-stdout-on-error \
        -- bash /tmp/qa/adv/subject/scripts/run.sh {args} {input}

    # differential testing against your own reference implementation (oracle) of the spec
    python3 fuzz_cli.py --out-dir evidence/adversarial-tester/diff --oracle 'python3 /tmp/qa/ref.py' \
        --normalize -- bash /tmp/qa/adv/subject/scripts/run.sh

Findings (deduplicated by signature) are:
  crash            fatal signal (SEGV/ABRT/...) directly or via a shell (exit 128+N)
  stack_trace      unhandled exception / panic signature on stderr
  hang             exceeded --timeout
  killed           SIGKILL we did not send (OOM killer?)
  unexpected_exit  exit code not in --ok-exit
  stdout_on_error  (with --empty-stdout-on-error) non-zero exit but stdout was not empty
  mismatch         (with --oracle) exit code or stdout differs from the oracle's

Outputs in --out-dir:
  summary.json                      runs, verdict histogram, exit-code histogram, findings, slowest runs
  findings/<n>-<verdict>/input.bin  reproducer input (minimised with --minimize)
  findings/<n>-<verdict>/case.json  argv, exit code, stderr head, signature
  findings/<n>-<verdict>/repro.sh   `bash repro.sh` reproduces it (run from the same cwd)
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shlex
import shutil
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

sys.dont_write_bytecode = True  # never leave __pycache__ next to the plugin scripts
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_case import parse_exit_list, run_case  # noqa: E402

SEED_CORPUS = [
    b"", b"hello world\n", b"The the THE cat\r\n", b"a,b;c.d\n", b"123 456 123\n",
    "caf\u00e9 na\u00efve \u65e5\u672c\u8a9e \U0001F600\n".encode(), b"\xff\xfe\x00bad\xc3\x28\n",
    b"\xef\xbb\xbfbom start\n", b"x" * 1000 + b"\n", b"\n\n\n", b"   \t  ", b'{"a": [1, 2, {"b": null}]}\n',
    b"line1\rline2\r", b"\x00\x00\x00", b"key=value\nkey2 = value 2\n", b"id,name\n1,\"a,b\"\n",
]
INTERESTING = [
    b"\x00", b"\xff", b"\xfe", b"\xc3\x28", b"\xc0\xaf", b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"\xef\xbb\xbf",
    b"\xff\xfe", b"\r\n", b"\r", b"\n", b"\t", b" ", b"\x1b[31m", b"\x7f", b"%s%n%x", b"{{7*7}}", b"${HOME}",
    b"$(id)", b"`id`", b"'", b'"', b"\\", b"../../../../etc/passwd", b"\xe2\x80\xae", b"\xf0\x9f\x98\x80",
    b"\xcc\x81", b"\xe2\x80\x8b", b"-", b"--", b"0", b"-1", b"9" * 30, b"NaN", b"1e309", b"[" * 64, b"{\"a\":" * 32,
    b"]]]]", b"A" * 4096, b"\n" * 1000,
]
ARG_VALUES = [
    "", "0", "1", "-1", "+1", "2", "007", "0x10", "1e3", "1.5", "2147483647", "2147483648", "-2147483649",
    "9223372036854775808", "99999999999999999999999", "abc", " 5", "5 ", "\u0663", "\uff11", "NaN", "inf",
    "-", "--", "=", "\udcff", "x" * 10000, "TEXT", "text", "json", "JSON", "xml", "/nonexistent/file",
    "/dev/null", "/", "../../etc/passwd", "a b", "$(id)", "%s", "\n", "\u00e9",
]
EXTRA_ARGS = ["--", "-", "---", "-x", "--zz-unknown", "--help", "-h", "--version", "/nonexistent/second-file", ""]


def mutate(rng: random.Random, data: bytes, seeds: list[bytes], max_size: int) -> bytes:
    b = bytearray(data)
    for _ in range(rng.randint(1, 4)):
        op = rng.randrange(10)
        pos = rng.randint(0, len(b))
        if op == 0 and b:  # bit flip
            i = rng.randrange(len(b))
            b[i] ^= 1 << rng.randrange(8)
        elif op == 1 and b:  # random byte
            b[rng.randrange(len(b))] = rng.randrange(256)
        elif op == 2:  # insert interesting token
            b[pos:pos] = rng.choice(INTERESTING)
        elif op == 3 and b:  # delete range
            n = rng.randint(1, max(1, len(b) // 4))
            del b[pos:pos + n]
        elif op == 4 and b:  # duplicate a chunk many times
            n = rng.randint(1, min(64, len(b)))
            start = rng.randrange(0, max(1, len(b) - n + 1))
            b[pos:pos] = bytes(b[start:start + n]) * rng.choice([2, 10, 100, 1000])
        elif op == 5:  # splice with another seed
            other = rng.choice(seeds)
            b = b[:pos] + bytearray(other[rng.randint(0, len(other)):])
        elif op == 6 and b:  # truncate
            b = b[:rng.randrange(len(b))]
        elif op == 7:  # swap case of a region
            n = rng.randint(1, 64)
            b[pos:pos + n] = bytes(b[pos:pos + n]).swapcase()
        elif op == 8:  # line ending change
            b = bytearray(bytes(b).replace(b"\n", rng.choice([b"\r\n", b"\r", b"\n\n", b""])))
        else:  # random bytes run
            b[pos:pos] = rng.randbytes(rng.randint(1, 64))
        if len(b) > max_size:
            b = b[:max_size]
    return bytes(b)


def generate(rng: random.Random, max_size: int) -> bytes:
    kind = rng.randrange(9)
    n = rng.choice([0, 1, 2, 16, 256, 4096, 65536, max_size])
    n = min(n, max_size)
    if kind == 0:
        return rng.randbytes(n)
    if kind == 1:
        return bytes(rng.choice(b"abcXYZ019 \t\n.,;:-_'\"") for _ in range(min(n, 65536)))
    if kind == 2:
        chars = "a\u00e9\u00df\u65e5\U0001F600 \n\u200b\u0301\u202e"
        return "".join(rng.choice(chars) for _ in range(min(n, 16384))).encode("utf-8")
    if kind == 3:
        return b"".join(rng.choice(INTERESTING) for _ in range(rng.randint(1, 200)))[:max_size]
    if kind == 4:  # one huge line without newline
        return (rng.choice([b"a", b"Ab1", b"\xff"]) * max(1, n))[:max_size]
    if kind == 5:  # many tiny lines
        return b"x\n" * max(1, n // 2)
    if kind == 6:  # whitespace / separators only
        return bytes(rng.choice(b" \t\r\n.,;!?") for _ in range(min(n, 65536)))
    if kind == 7:  # deep nesting
        d = rng.choice([10, 1000, 100000])
        return (b"[" * d + b"]" * d)[:max_size]
    return b""


def fuzz_args(rng: random.Random, pool: list[str]) -> list[str]:
    out: list[str] = []
    for _ in range(rng.randint(0, 4)):
        r = rng.random()
        if r < 0.12:
            out.append(rng.choice(EXTRA_ARGS))
            continue
        opt = rng.choice(pool)
        form = rng.randrange(5)
        val = rng.choice(ARG_VALUES)
        if form == 0 or "=" in opt:
            out.append(opt)  # bare (maybe missing value)
        elif form == 1:
            out.append(f"{opt}={val}")
        elif form == 2:
            out += [opt, val, opt, rng.choice(ARG_VALUES)]  # repeated
        else:
            out += [opt, val]
    return out


def build_argv(template: list[str], input_path: str | None, args: list[str]) -> list[str]:
    argv: list[str] = []
    placed = False
    for tok in template:
        if tok == "{args}":
            argv += args
            placed = True
        elif "{input}" in tok:
            argv.append(tok.replace("{input}", input_path or ""))
        else:
            argv.append(tok)
    if not placed:
        argv += args
    return argv


_NORM_RX = [(re.compile(r"'[^']*(?:'|$)|\"[^\"]*(?:\"|$)|`[^`]*(?:`|$)"), "Q"), (re.compile(r"/tmp/\S+"), "/tmp/P"),
            (re.compile(r"0x[0-9a-fA-F]+"), "0xX"), (re.compile(r"\d+"), "N")]


def normalise(text: str | None) -> str:
    text = (text or "")[:300]
    for rx, rep in _NORM_RX:
        text = rx.sub(rep, text)
    return text


def norm_stdout(data: str, mode_json: bool, normalize: bool) -> object:
    if mode_json:
        try:
            return json.loads(data)
        except ValueError:
            return ("<invalid json>", data)
    if normalize:
        return [ln.rstrip() for ln in data.rstrip("\r\n").splitlines()]
    return data


def bash_quote(s: str) -> str:
    raw = os.fsencode(s)
    if all(32 <= c < 127 for c in raw):
        return shlex.quote(s)
    return "$'" + "".join(chr(c) if 32 <= c < 127 and chr(c) not in "'\\" else f"\\x{c:02x}" for c in raw) + "'"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--iterations", type=int, default=2000, help="max cases (default 2000)")
    ap.add_argument("--time-budget", type=float, default=120.0, help="stop starting new cases after S seconds (default 120)")
    ap.add_argument("--timeout", type=float, default=10.0, help="per-case timeout in seconds (default 10)")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--ok-exit", default="0", help="legitimate exit codes, e.g. 0,1,2 (default 0)")
    ap.add_argument("--seed-file", action="append", default=[])
    ap.add_argument("--seed-dir", action="append", default=[])
    ap.add_argument("--max-size", type=int, default=1 << 20, help="max generated input size in bytes (default 1 MiB)")
    ap.add_argument("--arg-pool", default="", help="comma-separated option names to fuzz, e.g. '--top,--format'")
    ap.add_argument("--no-input-fuzz", action="store_true", help="only fuzz arguments (stdin = a fixed small seed)")
    ap.add_argument("--empty-stdout-on-error", action="store_true", help="flag non-zero exits that wrote to stdout")
    ap.add_argument("--oracle", help="reference command (shell words; same {input}/{args} placeholders)")
    ap.add_argument("--normalize", action="store_true", help="oracle compare: ignore trailing whitespace/newlines")
    ap.add_argument("--json-compare", action="store_true", help="oracle compare: parse both stdouts as JSON")
    ap.add_argument("--minimize", action="store_true", help="shrink crashing inputs (<= --minimize-runs runs each)")
    ap.add_argument("--minimize-runs", type=int, default=48)
    ap.add_argument("--cwd")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    template = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not template:
        ap.error("missing command after --")
    oracle_t = shlex.split(a.oracle) if a.oracle else None
    ok_exit = parse_exit_list(a.ok_exit) or {0}
    pool = [p for p in a.arg_pool.split(",") if p]
    file_mode = any("{input}" in t for t in template)
    capture = (1 << 20) if oracle_t else 2000  # oracle comparison needs (up to 1 MiB of) the full stdout

    seeds = list(SEED_CORPUS)
    for f in a.seed_file:
        seeds.append(open(f, "rb").read()[: a.max_size])
    for d in a.seed_dir:
        for root, _, files in os.walk(d):
            for fn in sorted(files):
                try:
                    seeds.append(open(os.path.join(root, fn), "rb").read()[: a.max_size])
                except OSError:
                    pass
    user_seeds = len(seeds) - len(SEED_CORPUS)

    os.makedirs(a.out_dir, exist_ok=True)
    work = tempfile.mkdtemp(prefix="fuzz_cli-")
    lock = threading.Lock()
    verdicts: Counter = Counter()
    exit_codes: Counter = Counter()
    findings: dict[tuple, dict] = {}
    durations: list[tuple[float, int]] = []

    def make_case(i: int) -> tuple[bytes, list[str]]:
        rng = random.Random(f"{a.seed}:{i}")
        if a.no_input_fuzz:
            data = seeds[i % len(seeds)] if i < len(seeds) else rng.choice(seeds)
        elif i < len(seeds):
            data = seeds[i]
        elif rng.random() < 0.7:
            data = mutate(rng, rng.choice(seeds), seeds, a.max_size)
        else:
            data = generate(rng, a.max_size)
        args = fuzz_args(rng, pool) if pool and (i >= len(seeds) or a.no_input_fuzz) else []
        return data, args

    def execute(t: list[str], data: bytes, args: list[str], tag: str) -> tuple[dict, list[str]]:
        path = None
        if file_mode:
            path = os.path.join(work, f"{tag}.bin")
            with open(path, "wb") as f:
                f.write(data)
        argv_ = build_argv(t, path, args)
        res = run_case(argv_, stdin_bytes=None if file_mode else data, timeout=a.timeout, cwd=a.cwd,
                       expect_exit=ok_exit, max_capture=capture, name=tag, sample_interval=0.2)
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
        return res, argv_

    def classify(res: dict, data: bytes, args: list[str], tag: str) -> tuple[str, tuple]:
        verdict = res["verdict"]
        if verdict == "ok" and a.empty_stdout_on_error and res["exit_code"] not in (0, None) and res["stdout_bytes"]:
            verdict = "stdout_on_error"
        if verdict == "ok" and oracle_t:
            ores, _ = execute(oracle_t, data, args, tag + "-oracle")
            if not ores["timed_out"]:
                same_exit = ores["exit_code"] == res["exit_code"]
                same_out = True
                if same_exit and res["exit_code"] == 0:
                    if a.json_compare or a.normalize:
                        same_out = norm_stdout(res["stdout_head"], a.json_compare, a.normalize) == \
                            norm_stdout(ores["stdout_head"], a.json_compare, a.normalize)
                    else:
                        same_out = res["stdout_sha256"] == ores["stdout_sha256"]
                if not (same_exit and same_out):
                    verdict = "mismatch"
                    res["oracle_exit_code"] = ores["exit_code"]
                    res["oracle_stdout_head"] = ores["stdout_head"]
        if verdict == "unexpected_exit":
            key = (verdict, res["exit_code"], res["signal"])
        elif verdict in ("crash", "killed"):
            key = (verdict, res["signal"], normalise(res.get("stack_trace_line")))
        elif verdict == "stack_trace":  # header line + last stderr line (usually the exception type/message)
            key = (verdict, res.get("stack_trace"),
                   normalise(f"{res.get('stack_trace_line')} | {res.get('stderr_last_line')}"))
        elif verdict == "mismatch":
            key = (verdict, res["exit_code"], res.get("oracle_exit_code"))
        else:
            key = (verdict, res["exit_code"])
        return verdict, key

    def one(i: int) -> None:
        data, args = make_case(i)
        res, argv_ = execute(template, data, args, f"c{i}")
        verdict, key = classify(res, data, args, f"c{i}")
        with lock:
            verdicts[verdict] += 1
            exit_codes[str(res["exit_code"])] += 1
            durations.append((res["duration_s"], i))
            if verdict != "ok":
                f = findings.get(key)
                if f is None:
                    findings[key] = {"verdict": verdict, "signature": list(map(str, key)), "count": 1, "case": i,
                                     "data": data, "args": args, "argv": argv_, "result": res}
                else:
                    f["count"] += 1
                    if len(data) < len(f["data"]):  # keep the smallest reproducer
                        f.update(case=i, data=data, args=args, argv=argv_, result=res)

    t0 = time.monotonic()
    started = 0
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        pending = set()
        while started < a.iterations and time.monotonic() - t0 < a.time_budget:
            while len(pending) < a.jobs * 2 and started < a.iterations:
                pending.add(ex.submit(one, started))
                started += 1
            done, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
            for d in done:
                d.result()
        for d in pending:
            d.result()

    def still_fails(data: bytes, args: list[str], key: tuple) -> bool:
        res, _ = execute(template, data, args, "min")
        return classify(res, data, args, "min")[1] == key

    out_findings = []
    for n, (key, f) in enumerate(sorted(findings.items(), key=lambda kv: kv[1]["case"]), 1):
        data = f["data"]
        if a.minimize and len(data) > 1 and f["verdict"] != "hang":
            budget = a.minimize_runs
            chunk = len(data) // 2
            while chunk >= 1 and budget > 0:
                i = 0
                shrunk = False
                while i < len(data) and budget > 0:
                    cand = data[:i] + data[i + chunk:]
                    budget -= 1
                    if still_fails(cand, f["args"], key):
                        data, shrunk = cand, True
                    else:
                        i += chunk
                if not shrunk:
                    chunk //= 2
            f["data"] = data
        d = os.path.join(a.out_dir, "findings", f"{n:02d}-{f['verdict']}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "input.bin"), "wb") as fh:
            fh.write(data)
        argv_ = build_argv(template, os.path.join(d, "input.bin"), f["args"]) if file_mode else build_argv(template, None, f["args"])
        repro = "#!/usr/bin/env bash\n# reproduces fuzz finding %s (%s); run from the fuzzing cwd\n" % (n, f["verdict"])
        repro += "timeout %s %s" % (int(a.timeout) + 1, " ".join(bash_quote(x) for x in argv_))
        if not file_mode:
            repro += " < %s" % shlex.quote(os.path.join(d, "input.bin"))
        repro += "\necho \"exit=$?\"\n"
        with open(os.path.join(d, "repro.sh"), "w") as fh:
            fh.write(repro)
        r = f["result"]
        case = {"verdict": f["verdict"], "signature": f["signature"], "count": f["count"], "first_case": f["case"],
                "argv": [os.fsencode(x).decode("utf-8", "backslashreplace") for x in argv_],
                "input_bytes": len(data), "input_head": data[:300].decode("utf-8", "backslashreplace"),
                "exit_code": r["exit_code"], "signal": r["signal"], "timed_out": r["timed_out"],
                "duration_s": r["duration_s"], "stack_trace": r.get("stack_trace"),
                "stack_trace_line": r.get("stack_trace_line"), "stderr_head": r["stderr_head"],
                "stdout_head": r["stdout_head"][:500], "oracle_exit_code": r.get("oracle_exit_code"),
                "oracle_stdout_head": (r.get("oracle_stdout_head") or "")[:500] or None}
        with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(case, fh, indent=2, ensure_ascii=False)
        out_findings.append({"id": n, "dir": d, "reproducer": os.path.join(d, "repro.sh"), **{
            k: case[k] for k in ("verdict", "signature", "count", "exit_code", "signal", "input_bytes",
                                 "stack_trace_line", "stderr_head")}})
        out_findings[-1]["stderr_head"] = (case["stderr_head"] or "")[:400]

    durations.sort(reverse=True)
    summary = {
        "command": template, "oracle": oracle_t, "file_mode": file_mode, "seed": a.seed,
        "ok_exit": sorted(ok_exit), "arg_pool": pool, "seeds": {"builtin": len(SEED_CORPUS), "user": user_seeds},
        "runs": sum(verdicts.values()), "duration_s": round(time.monotonic() - t0, 2),
        "verdicts": dict(verdicts), "exit_codes": dict(exit_codes),
        "unique_findings": len(out_findings), "findings": out_findings,
        "slowest_runs": [{"case": i, "duration_s": d} for d, i in durations[:5]],
    }
    with open(os.path.join(a.out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
    shutil.rmtree(work, ignore_errors=True)
    print(f"fuzz: {summary['runs']} runs in {summary['duration_s']}s, verdicts={dict(verdicts)}, "
          f"unique findings={len(out_findings)} -> {os.path.join(a.out_dir, 'summary.json')}", file=sys.stderr)
    for f in out_findings:
        print(f"  #{f['id']} {f['verdict']} x{f['count']} exit={f['exit_code']} signal={f['signal']} "
              f"{f['signature'][-1][:100]} -> {f['reproducer']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
