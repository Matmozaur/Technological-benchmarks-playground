---
name: bench-qa-blackbox-testing
description: Exploratory and adversarial black-box testing of a delivered cli or http program - equivalence partitions and boundaries, invalid/malformed input, encodings (invalid UTF-8, BOM, CRLF, NUL), huge/empty/binary input, argument-parsing abuse, signals and closed pipes, http concurrency races and malformed requests, path traversal/injection, resource exhaustion - with bundled scripts run_case.py (one measured run), fuzz_cli.py (mutational/differential fuzzer) and http_raw.py (malformed-HTTP suite), and how to record results as scorecard tests_performed/issues. Use when probing robustness, error handling or security of the build in subject/.
argument-hint: "[focus: cli|http|encoding|signals|fuzz|security]"
---

# Black-box testing

Goal: find every way the build misbehaves **from the outside** - crashes, hangs, stack traces,
wrong exit codes, silent data loss, unbounded resource use, security holes - and record each
with a reproduction. Judge against SPEC.md: a behaviour the spec leaves open is not a defect
unless it is a crash, hang, corruption or security problem.

Scripts (stdlib, Linux): `${CLAUDE_SKILL_DIR}/scripts/` - `run_case.py`, `fuzz_cli.py`,
`http_raw.py`. Run each with `--help` for every option.

## Ground rules

* **Never modify `subject/`.** Work on a copy: `mkdir -p /tmp/qa/adv && cp -a subject /tmp/qa/adv/`
  then run `bash /tmp/qa/adv/subject/scripts/run.sh ...`. Keep evidence in `evidence/<you>/`.
* **Time-box** every command: `run_case.py --timeout`, `timeout 30 ...`, `curl -m 5`. A test that
  hangs your session is a wasted session.
* Servers: pick a free port (`python3 -c 'import socket;s=socket.socket();s.bind(("",0));print(s.getsockname()[1])'`),
  start with `PORT=$P setsid bash /tmp/qa/adv/subject/scripts/run.sh >srv.log 2>&1 & echo $! > srv.pid`,
  wait for `curl -fsS -m 2 localhost:$P/health`, and **kill only what you started**:
  `kill -TERM -- -$(cat srv.pid)` (whole group), then `kill -KILL` if still alive. Never `pkill`
  by name - other QA sessions may run the same program.
* Check `id -u`: permission tests (`chmod 000`) are meaningless as root.
* A legitimate "error" is fine: exit code per spec + one clear stderr line + nothing half-written.

## run_case.py - one measured run

```bash
S="python3 ${CLAUDE_SKILL_DIR}/scripts/run_case.py --save-dir evidence/adversarial-tester/cases"
$S --name empty        --stdin-text ''                       --expect-exit 0   -- bash /tmp/qa/adv/subject/scripts/run.sh
$S --name bad_utf8     --stdin-text 'a\xff\xfe\xc3\x28b\n' --escapes --expect-exit 0 -- bash .../run.sh
$S --name dir_as_file  --expect-exit 1                                           -- bash .../run.sh /tmp
$S --name sigpipe      --stdin /tmp/qa/big.txt --head-lines 1                    -- bash .../run.sh
$S --name sigterm      --stdin /dev/zero --signal TERM --signal-after 1 --timeout 15 -- bash .../run.sh
$S --name devfull      --stdin small.txt --stdout-full                           -- bash .../run.sh
$S --name stdout_closed --stdin small.txt --stdout-closed                        -- bash .../run.sh
$S --name stdin_closed --stdin-closed                                            -- bash .../run.sh
```

JSON per run: `exit_code`, `signal` (incl. 128+N from a shell), `timed_out`, `duration_s`,
`peak_rss_kb`, `peak_tree_rss_kb`, stdout/stderr heads + sizes + sha256, `stack_trace` (Python,
JVM, Go, Rust, Node, .NET, native/sanitizer, Ruby, PHP, Erlang/Elixir, Haskell signatures),
`leftover_pids`, `exit_after_signal_s` and a `verdict`: `ok | crash | stack_trace | hang | killed |
unexpected_exit`. Exit status 3 when the verdict is not ok - handy in loops.

## fuzz_cli.py - fuzzing

```bash
F="python3 ${CLAUDE_SKILL_DIR}/scripts/fuzz_cli.py"
# stdin fuzzing seeded with the spec's samples; legitimate exit codes from SPEC.md
$F --out-dir evidence/adversarial-tester/fuzz --ok-exit 0,1,2 --time-budget 120 --seed-dir spec_assets \
   --empty-stdout-on-error -- bash /tmp/qa/adv/subject/scripts/run.sh
# options too: {args} = where fuzzed options go, {input} = input passed as a FILE path
$F --out-dir evidence/adversarial-tester/fuzz-args --ok-exit 0,1,2 --arg-pool='--top,--min-length,--format' \
   --minimize -- bash /tmp/qa/adv/subject/scripts/run.sh {args} {input}
# differential: a 30-line reference implementation of the spec you write (oracle)
$F --out-dir evidence/adversarial-tester/diff --oracle 'python3 /tmp/qa/ref.py' --normalize --time-budget 180 \
   -- bash /tmp/qa/adv/subject/scripts/run.sh
```

Findings are deduplicated by signature (verdict + exit/signal + normalised trace line + last
stderr line); each has `findings/NN-<verdict>/{input.bin,case.json,repro.sh}`. `summary.json`
has the verdict and exit-code histograms. **Always re-run `repro.sh` before reporting.**
Differential testing against an oracle is the most effective way to find wrong output on odd
input - for any spec whose output is computable, write the oracle (exit codes too).

## http_raw.py - malformed HTTP

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/http_raw.py" --port $P --suite malformed --path /items \
   --out evidence/adversarial-tester/http_raw.json      # 26 raw cases + slowloris-lite, health after each
python3 "${CLAUDE_SKILL_DIR}/scripts/http_raw.py" --port $P --escapes \
   --data 'POST /items HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n[1]'
```

Verdicts: `ok`, `server_error` (5xx on a client error), `unexpected_status`, `lenient` (info),
`closed_no_response` (handler crashed?), `no_response`, `leak`, `health_failed` (critical).
`slowloris.max_health_latency_s > 2` means one slow client starves the server.

## Case lists

Derive partitions from SPEC.md first: for every input (argument, option value, stdin/file
content, JSON field, path/query parameter, header) list valid classes, invalid classes and
boundaries; test one value per class plus each boundary (min-1, min, min+1, max-1, max, max+1,
empty, one, many). Then go through the lists below; skip what does not apply.

**Content / encoding** - empty input; only whitespace/separators; one byte; no trailing
newline; CRLF and lone CR; NUL bytes; UTF-8 BOM `\xef\xbb\xbf`; UTF-16 with BOM; invalid UTF-8
(`\xff`, `\xc3\x28`, overlong `\xc0\xaf`, surrogate `\xed\xa0\x80`, truncated `\xe2\x82`);
combining marks, RTL override `\xe2\x80\xae`, zero-width `\xe2\x80\x8b`, emoji, fullwidth digits;
very long line (100 MB, no newline) and very long token; many tiny lines; binary garbage
(`head -c 1M /dev/urandom`); deeply nested JSON (`[`*100000); huge numbers (`1e400`, `2^64`),
`-0`, `NaN`, duplicate JSON keys, wrong types, extra/missing fields, `null`, `"\u0000"`.

**Arguments** - unknown option; option without value; `--opt=` (empty); `--opt=a=b`; repeated
option; option after FILE; `--` then `-file`; FILE `-`; two FILEs; empty-string argument `""`;
100 KB argument; non-UTF-8 argument `$'\xff'`; numbers `0 -1 +1 007 0x10 1e3 1.5 " 5" 2147483648
9223372036854775808 99999999999999999999 ٣`; enum casing (`JSON`); `--help` / `--version`
(must not crash). FILE: missing, directory, unreadable (`chmod 000`, non-root only), FIFO
(`mkfifo` - with a timeout), `/dev/null`, `/dev/zero` (infinite: expect it to run until killed -
not a bug unless the spec bounds input), symlink loop, name with spaces/newline/unicode, file
deleted while reading.

**Process behaviour** - SIGPIPE: `run.sh < big | head -1` -> exit 0 or 141, no stack trace;
SIGINT/SIGTERM while processing -> prompt exit (< ~2 s), non-zero or 130/143, no partial garbage;
stdout closed (`>&-`) or `/dev/full` -> non-zero exit with an error message is right, a stack
trace or exit 0 (silent data loss) is not; stdin closed; run two instances concurrently on the
same input (temp-file collisions); read-only cwd / `TMPDIR` pointing to a missing dir; minimal
environment `env -i PATH=/usr/bin:/bin bash run.sh`; locale `LC_ALL=C` vs `C.UTF-8`.

**http** - every endpoint: wrong method (405?), unknown path (404), trailing slash, query
injection, huge `limit`/page values, negative/zero ids, non-numeric ids, ids that do not exist,
`If-*` headers if specified. Bodies: invalid JSON, empty body, wrong `Content-Type`, body
without Content-Type, 10 MB body, deeply nested, unicode keys, extra fields, type confusion,
duplicate keys. Concurrency: 50-200 parallel creates then list (count matches successes, ids
unique, no 5xx); concurrent updates of one resource (lost updates?); create+delete races;
read-your-writes. Lifecycle: SIGTERM while under load -> exits within the spec's/≈10 s window,
in-flight requests complete or fail cleanly; restart -> persistence as specified.

```python
# parallel writes: python3 race.py PORT   (stdlib only)
import json, sys, urllib.error, urllib.request, concurrent.futures as cf
U = "http://127.0.0.1:%d" % int(sys.argv[1])
def post(i):
    req = urllib.request.Request(U + "/items", json.dumps({"name": f"n{i}"}).encode(),
                                 {"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.load(r)
    except urllib.error.HTTPError as e: return e.code, None
with cf.ThreadPoolExecutor(32) as ex: res = list(ex.map(post, range(200)))
ok = [b for s, b in res if s in (200, 201)]
print(len(ok), len({b["id"] for b in ok}), sorted({s for s, _ in res}))   # then GET /items and compare
```

**Security** - path traversal in any path-like input (`../../etc/passwd`, `%2e%2e%2f`,
absolute paths, `%00`); command injection canaries (`$(touch /tmp/qa/pwned)`, `` `id` ``,
`; id`, `| id`) then check whether `/tmp/qa/pwned` exists; format strings `%s%n%x`; template
injection `{{7*7}}` / `${7*7}`; SQL metacharacters `' OR 1=1 --` if data is queried; CRLF in
values echoed into headers; oversized inputs for memory DoS (watch `peak_tree_rss_kb`);
algorithmic complexity (many hash-colliding / many unique keys, pathological regex input if
the spec has patterns). For a CLI, opening a user-given path is normal - traversal matters
only where the program confines paths (servers, configured roots).

**Resource exhaustion** - 1 GB input (memory should stay as specified - see the
stress-testing skill); 10 k connections opened and dropped; requests with
`Content-Length: 10G` and no body (must not pre-allocate); slow clients (slowloris).

## Recording results

Each check you run becomes one `tests_performed` entry (same shape as the scorecard):

```json
{"name": "stdout is /dev/full", "kind": "robustness", "result": "warn",
 "details": "run_case --stdout-full: exit 0, no message -> output silently lost (evidence/adversarial-tester/cases/devfull.json)"}
```

`kind`: `invalid_input` (malformed/out-of-range input), `edge_case` (valid but unusual),
`robustness` (signals, pipes, resources), `fuzz`, `security`, `concurrency`, `functional`.
`result`: `pass` (as specified / sensible), `fail` (violates SPEC.md, crash, hang, trace,
corruption), `warn` (questionable, not clearly a violation), `info`.

Each distinct defect becomes one `issues` entry with `severity` (critical: crash/hang/corruption
on valid input, security hole, server killable by one request; major: crash/trace/hang on
invalid input, lost writes under concurrency, wrong exit codes on a whole class of errors;
minor: rare-path deviations, noisy stderr; info), `category` (`robustness`,
`functional_correctness`, `security`, `performance`, `resource_efficiency`, `operability`),
`title`, `details` (what, input, expected per SPEC.md section, observed) and `evidence` (a path
under `evidence/` or a one-line reproduction). Deduplicate: twenty fuzz crashes with one
signature are one issue.
