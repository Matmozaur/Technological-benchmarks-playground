# harness_lib

Technology-agnostic black-box test harness library shared by every agentic_dev
harness (see `docs/ARCHITECTURE.md` §6 / §6.1). Python ≥ 3.11, **standard library
only**, Linux (`/proc` is used for memory measurement).

The orchestrator copies this directory verbatim to `<harness>/harness_lib/`
before running a harness. **Never edit the copy**; harness code only imports it.
Harness scripts put their own directory on `PYTHONPATH`:

```bash
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
python3 -B -m harness_lib.runner --subject "$1" --tests "$HERE/tests" --out "$2"
```

`specs/smoke-wordfreq/harness/` is the reference harness built on this library.
Copy its layout (`run_acceptance.sh`, `run_perf.sh`, `tests/`, `perf/`, `HARNESS.md`).

## Modules

| Module | Contents |
| ------ | -------- |
| `subject.py` | `Subject`, `RunResult`, `Server`, `HttpResult`, `ServerStartError`, `free_port`, `kill_all_live` |
| `testing.py` | `@test`, `skip`, `SkipTest`, `Context`, `TestCase`, `discover`, `run_tests` (writes acceptance.json) |
| `runner.py`  | CLI: `python3 -m harness_lib.runner ...` (re-exports `testing`) |
| `expect.py`  | assertion helpers with diagnostic messages |
| `perf.py`    | `time_cli`, `http_load`, `metric`, `write_perf`, input generators, `run_perf_main`, `PerfContext` |
| `measure.py` | process-tree peak-RSS sampler, process-group signalling |

Everything listed is importable from the package root (`from harness_lib import ...`),
`perf` and `measure` as modules.

## Subject (the system under test)

```python
from harness_lib import Subject
subject = Subject(subject_dir, kind=None)
```

* The program is always `scripts/run.sh` (the delivery contract). An optional
  `delivery.json` in the subject only matters for HTTP subjects: it can set `kind`
  and `http.port_env` / `http.healthcheck_path` (defaults `PORT`, `/health`; a null
  healthcheck means TCP readiness). Missing or invalid is fine (`subject.delivery_error`
  says why). `subject.kind` = delivery `kind`, else the `kind` argument, else `"cli"`.
* `subject.delivery` is the parsed dict, `subject.dir` the resolved path.

### `subject.run(args=None, stdin=None, timeout=30, env=None, cwd=None, max_output=128 MiB) → RunResult`

Runs `bash <subject>/<run script> *args` in its own session / process group.

* `args`: list (str / int / `os.PathLike` items) — or a single string, split with `shlex`.
* `stdin`: `None` (empty, `/dev/null`), `bytes`, `str` (UTF-8), an `os.PathLike`
  (that file is connected directly as stdin — use it for big inputs), or a binary
  file object with `fileno()`.
* `env`: merged over the harness environment; a value of `None` removes the
  variable. The harness's own directory is removed from `PYTHONPATH`, so harness
  modules never leak into a Python subject.
* `cwd`: defaults to the subject dir (as the delivery contract requires).
* On timeout the whole process group gets SIGKILL: `timed_out=True`,
  `returncode=-9`. After the main process exits, stragglers left in its process
  group (background children) are killed too.
* Output beyond `max_output` bytes per stream is drained and dropped
  (`output_truncated=True`).
* Never raises for subject behaviour (a missing run script is exit code 127).

`RunResult` fields: `returncode, stdout, stderr` (str, UTF-8 with replacement),
`stdout_bytes, stderr_bytes, duration_s, timed_out, peak_rss_kb, args,
output_truncated`; properties `ok` (exit 0, no timeout), `crashed` (timeout, killed
by a signal, or exit ≥ 128 as reported by the bash wrapper); `describe()` gives a
short summary for assertion messages.

**Peak RSS** is sampled every 20 ms from `/proc`: the sum of `VmRSS` over the
process and all descendants (same session/group or by parent chain), combined
with each process's `VmHWM` high-water mark so spikes between samples are not
lost. It includes the `bash run.sh` wrapper (~3–4 MB, the same for every subject).
`RUSAGE_CHILDREN` is used only when `/proc` gave nothing.

### `subject.server(timeout=60, env=None, port=None, args=None, stop_grace_s=5.0)` (context manager → `Server`)

Picks a free port (unless `port`), sets `env[port_env] = port`, starts the run
script with stdout/stderr captured to temp files, waits until
`GET <healthcheck_path>` answers with a status < 500 (IPv4, falling back to `::1`)
or, without a health check, until TCP accepts. If the process exits or the
timeout elapses it raises `ServerStartError` — a subclass of `AssertionError`, so
the test is reported **failed** (a subject fault) — including the server's stderr
tail. On exit: SIGTERM to the group, wait `stop_grace_s`, SIGKILL.

`Server`:

* `base_url`, `host`, `port`, `pid`, `startup_s`, `alive()`, `returncode`
* `request(method, path, json=None, body=None, headers=None, timeout=10) → HttpResult`;
  shortcuts `get/post/put/patch/delete(path, **kw)`. `json` is serialised with
  `Content-Type: application/json`; `body` may be bytes or str. **Never raises** for
  4xx/5xx; connection errors and timeouts give `status == 0` and `error`.
* `peak_rss_kb()`, `rss_kb()` (current), `logs(tail=20000)`, `stdout_text()`, `stderr_text()`
  (still available after stop)
* `stop(grace_s=5.0) → {"returncode", "graceful", "duration_s"}` — idempotent; also
  kept in `srv.shutdown`. Use it inside the `with` block to test SIGTERM handling.

`HttpResult(status, headers, body, duration_s, error)`: `headers` is a dict with
lower-case keys (repeated headers joined with `", "`); `.text`; `.json()` raises
`AssertionError` when the body is not JSON (subject fault → failed).

## Tests and the runner

```python
from harness_lib import test, skip

@test("cli.count_basic", requirements=["FR-1"], tags=["functional"], timeout=60)
def _(ctx):
    ...
```

* `requirements`: spec requirement IDs the test verifies (a string is accepted).
* `tags` ⊆ `functional, edge_case, invalid_input, robustness, concurrency, security, implied`
  (`implied`: the test covers a requirement from the harness's `HIDDEN.md`).
* Outcomes: return → `passed`; `AssertionError` → `failed` (message = assertion text,
  or the failing source line for a bare `assert`); `skip(reason)` → `skipped`; any
  other exception → `errored` (exception + traceback tail); exceeding `timeout` →
  `errored` (watchdog; every subject process / server still running is killed).
* Duplicate ids are kept as `<id>~dup2` and reported `errored`.
* Functions may take no argument.

`ctx` (`Context`): `ctx.subject`, `ctx.tmpdir` (fresh per test, deleted afterwards),
`ctx.test_id`, `ctx.out_dir`, `ctx.log(msg)` (goes to `acceptance.log`),
`ctx.path(name)` (path in tmpdir, parents created), `ctx.write(name, data) → Path`,
`ctx.run(...)` (= `subject.run`, logged), `ctx.server(**kw)` (= `subject.server`).

`run_tests(out_dir, modules_dir, subject_dir, pattern=None, tags=None, kind=None) → dict`

* Imports every `*.py` in `modules_dir` not starting with `_`, sorted by file
  name; tests run in that order, in definition order. `modules_dir` is on
  `sys.path` while tests run, so `_common.py`-style helper modules can be imported.
* A module that fails to import becomes an errored entry `import:<module>`; an empty
  directory an errored `discovery` entry. Never raises.
* Writes `<out_dir>/acceptance.json` exactly as in ARCHITECTURE.md §6 (messages are
  truncated to ~2000 chars) after **every** test — not-yet-run tests are listed as
  errored "not run", so a harness killed half-way still leaves a consistent file —
  plus `<out_dir>/acceptance.log` (per-test logs, full tracebacks).

CLI:

```text
python3 -m harness_lib.runner --subject DIR --tests DIR --out DIR [-k PATTERN] [--tag TAG] [--kind cli|http]
python3 -m harness_lib.runner --tests DIR --list     # self-check: discover and print, run nothing
```

Exit codes: 0 = acceptance.json written (outcomes are only in the JSON); 1 =
`--list` found import errors, duplicate ids or no tests; 2 = usage; 3 = could not
write the file; 130 = interrupted by SIGINT/SIGTERM (partial JSON written).

## Assertion helpers (`expect.py`)

All raise `AssertionError` with exit code, clipped stdout/stderr and, for text, a diff.

| Helper | Checks |
| ------ | ------ |
| `expect_exit(r, code_or_codes)` / `expect_ok(r)` | exit code (and not timed out) |
| `expect_stdout(r, expected)` | stdout equals `expected` (str: decoded text, bytes: raw) |
| `expect_empty_stdout(r)` | nothing on stdout |
| `expect_stderr_nonempty(r)` | a message on stderr |
| `expect_stderr_lines(r, max_lines=1, min_lines=1)` | number of non-blank stderr lines |
| `expect_json(r)` | stdout (RunResult) / body (HttpResult) parses as JSON → returns it |
| `expect_no_crash(r)` | not timed out, not killed by a signal |
| `expect_status(resp, code_or_codes)` | HTTP status |
| `expect_eq(actual, expected, what)` / `expect(cond, msg)` | generic |
| `diff_text(expected, actual)` | clipped unified diff (CR made visible) |

## Performance (`perf.py`)

* `metric(name, value, unit, better, kind, description="", error=None) → dict` —
  `better` ∈ `higher|lower`, `kind` ∈ `performance|resource`; `None`/NaN/inf values
  become `null` with an `error`.
* `write_perf(out_dir, metrics, notes="") → Path` — writes `perf.json` (§6) atomically.
* `time_cli(subject, args, stdin=None, repeats=3, timeout=120, env=None, warmup=0,
  validate=None, budget_s=None)` → `{"wall_s": median, "wall_s_all": [...],
  "peak_rss_kb": max, "ok", "error", "returncode", "runs"}`. `wall_s`/`peak_rss_kb`
  are `None` unless ok. Stops at the first failing / timed-out / invalid run
  (`validate(r)` returns an error string or raises AssertionError — never report a
  fast but wrong run), and once `budget_s` seconds were spent. Path stdin is
  re-opened for every run.
* `http_load(srv, method, path, concurrency=4, duration_s=5, json=None, body=None,
  headers=None, timeout=10, ok_status=None, max_requests=None, rate=None, request=None)` — HTTP load
  with one keep-alive connection per thread (TCP_NODELAY). Closed loop by default
  (back-to-back requests: measures throughput, a faster server gets more load).
  With `rate` (requests/s over all threads) it is open loop: request `i` is due at
  `start + i/rate` and its latency counts from that due time, so every subject gets
  the same load and queueing is not hidden. **Compare latencies only from a
  fixed-rate load**; a closed-loop p99 rewards a slow server, which gets less load.
  `path`/`json`/`body` may be callables of the request index; `request=f(i) → (method,
  path, json, headers)` replaces them all when even the method varies. Errors = no response
  or status not in `ok_status` (default 200–399). → `{"requests", "errors", "rps",
  "p50_ms", "p95_ms", "p99_ms", "max_ms", "mean_ms", "duration_s", "concurrency",
  "processes", "rate", "status_counts", "error_samples"}` (latencies and rps of successful
  requests). The threads are spread over several forked processes (a quarter of the
  CPUs, at most 8, per call; `$HARNESS_LOAD_PROCESSES` overrides it), so the callables
  must depend on the index only: counters and other state are not shared. On a 16-core
  machine the client reaches more than 20,000 req/s; keep `rate` well below what it can send.
* Input generators (deterministic, streaming, disk speed):
  * `generate_text(path, size_bytes, vocab_size=50000, seed=0, *, zipf_s=1.0,
    mixed_case=True, ...)` → `{"path", "bytes", "words", "unique_words", "counts"}`
    — exactly `size_bytes` of word-like text (Zipf vocabulary, ~10% capitalised,
    punctuation, tabs, CRLF, an occasional UTF-8 em dash); `counts` maps each
    lower-cased `[A-Za-z0-9]+` word to its exact count.
  * `write_repeated(path, size_bytes, unit=b"lorem ")` → `{"path", "bytes", "copies"}`.
  * `generate_unique_words(path, count)` / `unique_word(i)` — `count` distinct
    7-letter words, each once.
* `scale_factor()` — `HARNESS_PERF_SCALE` (default 1.0).
* `run_perf_main(fn, argv=None)` — entry point of a perf script (`<subject_dir>
  <out_dir>` or `--subject/--out`). Calls `fn(ctx)` with a `PerfContext`; catches
  everything (including SIGTERM), always writes `perf.json` (rewritten after every
  metric), `perf_details.json` from `ctx.details`, returns 0.

`PerfContext`: `subject`, `out_dir`, `tmpdir` (deleted at the end), `scale`,
`declare(name, unit, better, kind, description)` (a declared metric that is never
set is reported as `null` with an error), `set(name, value, error=None)`,
`add(metric_dict)`, `note(text)`, `log(msg)` (stderr), `details` (dict).

## Example: CLI test module

```python
# harness/tests/test_basic.py
from harness_lib import test, expect_exit, expect_stdout, expect_empty_stdout, expect_stderr_nonempty

@test("cli.counts_words", requirements=["FR-1", "FR-2"], tags=["functional"])
def _(ctx):
    f = ctx.write("in.txt", "a b a\n")
    r = ctx.run([f])
    expect_exit(r, 0)
    expect_stdout(r, "2\ta\n1\tb\n")

@test("cli.unknown_option", requirements=["IR-1"], tags=["invalid_input"])
def _(ctx):
    r = ctx.run(["--bogus"], stdin=b"")
    expect_exit(r, 2)
    expect_empty_stdout(r)
    expect_stderr_nonempty(r)
```

## Example: HTTP test module

```python
# harness/tests/test_items.py
from harness_lib import test, expect_status

@test("http.create_and_get", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    with ctx.server(timeout=60) as srv:
        created = expect_status(srv.post("/items", json={"name": "x"}), 201).json()
        got = expect_status(srv.get(f"/items/{created['id']}"), 200).json()
        assert got["name"] == "x", got

@test("http.malformed_json", requirements=["IR-2"], tags=["invalid_input"])
def _(ctx):
    with ctx.server() as srv:
        r = srv.post("/items", body=b"{not json", headers={"Content-Type": "application/json"})
        expect_status(r, 400)
        assert srv.alive(), "server died on malformed input\n" + srv.logs()

@test("http.graceful_sigterm", requirements=["OR-1"], tags=["robustness"])
def _(ctx):
    with ctx.server() as srv:
        info = srv.stop(grace_s=5)
        assert info["graceful"], f"server did not exit on SIGTERM within 5 s: {info}"
```

Starting a server per test is simple and isolates state; for many small checks
against one instance, share it inside one test or use a module-level helper.

## Example: perf script

```python
# harness/perf/perf_main.py   (run_perf.sh: python3 -B "$HERE/perf/perf_main.py" "$1" "$2")
from harness_lib import perf

def workload(p):
    p.declare("rps", "req/s", "higher", "performance", "GET /items, 8 connections, 10 s")
    p.declare("p99_ms", "ms", "lower", "performance", "p99 latency of the same load")
    p.declare("server_rss_mb", "MB", "lower", "resource", "peak RSS during the load")
    with p.subject.server() as srv:
        res = perf.http_load(srv, "GET", "/items", concurrency=8, duration_s=10 * p.scale)
        p.details["load"] = res
        err = f"{res['errors']} errors" if res["errors"] else None
        p.set("rps", res["rps"], error=err)
        p.set("p99_ms", res["p99_ms"], error=err)
        p.set("server_rss_mb", srv.peak_rss_kb() / 1024)

if __name__ == "__main__":
    raise SystemExit(perf.run_perf_main(workload))
```
