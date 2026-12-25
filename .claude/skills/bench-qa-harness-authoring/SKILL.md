---
name: bench-qa-harness-authoring
description: Write the shared, technology-agnostic black-box test harness for a benchmark spec (QA phase A) with harness_lib - directory layout, run_acceptance.sh / run_perf.sh templates that always write their JSON, cli and http test-module patterns, requirement tagging and balance, deterministic inputs, perf workload sizing with validated measurements, TEST_PLAN.md / CHANGE_REQUEST.md / HARNESS.md, a self-check script and a complete worked example. Use when creating, extending or repairing harness/ from SPEC.md (never from an implementation).
argument-hint: "[harness-dir]"
---

# Harness authoring (QA phase A)

You write **one** harness that is run, unchanged and without an LLM, against every
technology's build. Its pass rate and perf numbers feed the scores directly, so a harness
bug is unfair to everyone and a lenient/strict harness skews the comparison.

**Non-negotiable**
* Written from `SPEC.md` (+ `qa_notes.md`, `spec_assets/`) only. You never see an
  implementation in this phase.
* Python ≥ 3.11 **standard library only**, plus `harness/harness_lib/` (copied in for you -
  never edit it; read `harness/harness_lib/README.md` and the docstrings:
  `PYTHONPATH=harness python3 -c "import harness_lib; help(harness_lib)"`).
* Talks to the subject **only** through `harness_lib.Subject` (= `scripts/run.sh` +
  `delivery.json`). Never assume a technology, a file layout, a binary name, a port.
* Never writes into the subject. Inputs/outputs go to `ctx.tmpdir` / `p.tmpdir`.
* Deterministic: fixed literals or seeded generators; no wall-clock assertions in
  acceptance tests; no network.
* Always writes `acceptance.json` / `perf.json`, even if the subject is missing, broken or
  hangs - the scripts below guarantee it.
* Budgets: acceptance typically 1-5 min, perf typically 3-10 min for a correct build; the
  orchestrator kills each script after `harness.*_timeout_minutes` (default 20).

## Outputs (cwd = `qa/plan/`)

```
TEST_PLAN.md          requirement -> tests matrix, interpretations of ambiguous text, perf workloads,
                      what is left to exploratory QA (phase B)
CHANGE_REQUEST.md     one realistic change for the extensibility probe (from qa_notes.md if it has one)
harness/
├── HARNESS.md        coverage map, how to run, notes
├── harness_lib/      (given; do not edit)
├── tests/*.py        test modules (files starting with "_" are not collected: put helpers there)
├── perf/perf_main.py perf workloads
├── run_acceptance.sh bash run_acceptance.sh <subject_dir> <out_dir>  -> <out_dir>/acceptance.json
└── run_perf.sh       bash run_perf.sh <subject_dir> <out_dir>        -> <out_dir>/perf.json
```

A complete worked example (tiny `uniqcount` cli spec) is in `${CLAUDE_SKILL_DIR}/examples/uniqcount/`:
`SPEC.md`, `TEST_PLAN.md`, `CHANGE_REQUEST.md`, `harness/` (copy `run_acceptance.sh` and
`run_perf.sh` verbatim - they are generic) and `reference_subject/`. Read it before you start.

## Workflow

1. **Extract the contract.** List every requirement id with priority; for each, the concrete
   observable clauses (output format, ordering, exit codes, status codes, JSON shapes, limits).
   Mark every ambiguity.
2. **Write TEST_PLAN.md** (matrix like the example). For an ambiguous clause, decide which
   readings are reasonable and **accept all of them** - write the decision down. Hidden edge
   cases from `qa_notes.md`: the clear-cut ones become harness tests, the judgement calls are
   listed for exploratory QA.
3. **Write CHANGE_REQUEST.md**: take it from `qa_notes.md` when present; otherwise one
   realistic feature touching input handling + core logic + output, precise acceptance
   criteria, no implementation hints, doable in ~30 min by a competent developer.
4. **Write the tests, perf workloads, scripts and HARNESS.md** (patterns below).
5. **Self-check** (below) until it reports no ERROR, and look at every WARN.

## run_acceptance.sh / run_perf.sh

Copy `examples/uniqcount/harness/run_acceptance.sh` and `run_perf.sh` unchanged. What they do:

```bash
set -u                                  # NOT set -e: the fallback must run
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUBJECT="${1:?...}"; OUT="${2:?...}"; mkdir -p "$OUT"   # args may be relative to the caller's cwd
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"   # import harness_lib
python3 -m harness_lib.runner --subject "$SUBJECT" --tests "$HERE/tests" --out "$OUT"
#   run_perf.sh: timeout --kill-after=20 "${PERF_TIMEOUT_S:-1020}" python3 "$HERE/perf/perf_main.py" "$SUBJECT" "$OUT"
[ -s "$OUT/acceptance.json" ] || python3 - ... # write a valid empty result with an "error" note
```

## Test modules

```python
from harness_lib import (test, expect, expect_eq, expect_ok, expect_exit, expect_stdout,
                         expect_empty_stdout, expect_stderr_lines, expect_json, expect_no_crash,
                         expect_status)

@test("cli.top_basic", requirements=["FR-4"], tags=["functional"], timeout=60)
def _(ctx):                                   # assert/expect_* -> failed; other exception -> errored
    r = expect_ok(ctx.run(["--top", "2"], stdin=b"b a b c b a\n"))
    expect_stdout(r, "3\tb\n2\ta\n")          # str: decoded text, bytes: raw bytes; shows a diff
```

* `ctx.run(args, stdin=None|bytes|str|path, timeout=30, env=None)` -> `RunResult`
  (`returncode`, `stdout`/`stderr` str, `stdout_bytes`/`stderr_bytes`, `duration_s`,
  `timed_out`, `peak_rss_kb`, `crashed`). Use a **path** for big stdin.
* Files: `ctx.write("in.txt", data)` / `ctx.path("x")` give **absolute** paths in a fresh temp
  dir. Always pass absolute paths: `scripts/run.sh` normally `cd`s into its own directory.
* Ids: `<kind>.<area>_<case>` (`cli.json_shape`, `http.items_create_201`), unique, stable.
* Tags (only these): `functional edge_case invalid_input robustness concurrency security`.
* Parametrise with a loop and a default argument (`def _(ctx, argv=argv)`), see
  `examples/uniqcount/harness/tests/test_errors.py`.
* Failure messages are read later by the QA lead to decide "subject bug or harness bug": the
  `expect_*` helpers include exit code, clipped stdout/stderr and a diff - for hand-written
  checks put expected **and** actual in the message.

**http subjects**

```python
from concurrent.futures import ThreadPoolExecutor

@test("http.items_create_and_get", requirements=["FR-2"], tags=["functional"], timeout=120)
def _(ctx):
    with ctx.server(timeout=90) as srv:       # free port, waits for GET /health; one server per test
        item = expect_status(srv.request("POST", "/items", json={"name": "a"}), 201).json()
        got = expect_status(srv.request("GET", f"/items/{item['id']}"), 200).json()
        expect_eq(got.get("name"), "a", "name of the created item")

@test("http.items_invalid_json_400", requirements=["FR-5"], tags=["invalid_input"], timeout=120)
def _(ctx):
    with ctx.server() as srv:
        r = srv.request("POST", "/items", body=b"{not json", headers={"Content-Type": "application/json"})
        expect_status(r, 400)                 # or {400, 422} if the spec allows either
        expect(srv.alive, "server died after a malformed body")

@test("http.items_parallel_creates", requirements=["FR-2", "NFR-3"], tags=["concurrency"], timeout=180)
def _(ctx):
    with ctx.server() as srv:
        with ThreadPoolExecutor(16) as ex:
            res = list(ex.map(lambda i: srv.request("POST", "/items", json={"name": f"n{i}"}), range(200)))
        expect_eq(sorted({r.status for r in res}), [201], "statuses of 200 parallel creates")
        expect_eq(len({r.json()["id"] for r in res}), 200, "distinct ids (lost/duplicated writes?)")
```

One server per test keeps tests independent (state can't leak); JVM/.NET cold starts take a
few seconds, so keep http suites around 20-50 tests and give `timeout=` room for start-up.
`srv.request(method, path, json=None, body=None, headers=None, timeout=10)` -> `HttpResult`
(`status`, `headers`, `body` bytes, `.json()`, `.text`); also `srv.get/post/put/patch/delete`,
`srv.base_url`, `srv.alive`, `srv.peak_rss_kb()`, `srv.logs()`.

## What to assert - and what not

* Assert exactly what SPEC.md requires, as precisely as it states it (exact bytes when it pins
  the output format; parsed JSON values when "whitespace is not significant").
* Never assert: message wording (unless specified), log output, field order in JSON, extra
  JSON fields, timing, internal files, anything "nice to have".
* Ambiguity -> accept every reasonable reading (`expect_exit(r, {1, 2})`,
  `expect_status(r, {400, 422})`, tolerate an extra stderr line from a wrapper). Write it in
  TEST_PLAN.md.
* **One property per test** so partial compliance gets partial credit: exit code and output
  hygiene in separate tests; each option in its own tests.
* **Balance**: the pass rate is unweighted over tests. Rough guide: 3-8 tests per MUST, 2-4 per
  SHOULD, 1-2 per MAY; no requirement should carry more than ~1/3 of all tests (collapse long
  case lists into one test that reports all violations, like `cli.error_output_hygiene`).
  Typical suite: 25-80 tests.
* Every test is tagged with the requirement ids it checks; requirements that cannot be
  checked black-box in a deterministic test (most NFRs) are covered by perf metrics or left to
  exploratory QA - say which in HARNESS.md.

## Inputs

Literal byte strings for small cases (`b"a\r\nb\xff\n"`); seeded generators for big ones
(`random.Random(seed)`, `harness_lib.perf.generate_text / write_repeated /
generate_unique_words`, or copy `${CLAUDE_SKILL_DIR}/../bench-qa-stress-testing/scripts/gen_input.py`
into `harness/perf/` and import it). Compute the expected result from the generator (exact
counts), not by running anything. Use files under `ctx.tmpdir`/`p.tmpdir`, never `spec_assets/`
in place (copy them).

## Perf workloads (`perf/perf_main.py`)

```python
from harness_lib import perf

def workload(p):                               # p.subject, p.tmpdir, p.scale, p.log(), p.note()
    p.declare("wall_s_200mb", "s", "lower", "performance", "200 MB, 50k unique words, median of 3")
    p.declare("peak_rss_mb_200mb", "MB", "lower", "resource", "peak RSS on the same runs")
    data = perf.generate_text(p.tmpdir / "big.txt", int(200e6 * p.scale), 50_000, seed=1)
    top = min(data["counts"].items(), key=lambda kv: (-kv[1], kv[0]))   # expected first output line
    t = perf.time_cli(p.subject, [str(data["path"])], repeats=3, timeout=120, budget_s=240,
                      validate=lambda r: None if r.stdout.startswith(f"{top[1]}\t{top[0]}\n")
                      else f"unexpected first line {r.stdout[:80]!r}")
    p.set("wall_s_200mb", t["wall_s"], error=t["error"])
    p.set("peak_rss_mb_200mb", t["peak_rss_kb"] / 1024 if t["peak_rss_kb"] else None, error=t["error"])

if __name__ == "__main__":
    raise SystemExit(perf.run_perf_main(workload))   # always writes perf.json
```

* **Declare every metric first** - a crash or timeout still reports it (`value: null` + error).
* **Validate every timed run** (`validate=`): a fast but wrong or failing run is not a
  measurement (the self-check flags metrics measured against a do-nothing subject).
  For http: `perf.http_load(srv, method, path, concurrency, duration_s, json=..., ok_status=...)`
  and treat error rate > 1 % as no measurement (value null + error).
* **Both kinds**: `performance` (wall time, throughput, rps, p99) and `resource` (peak RSS,
  start-up time, server RSS under load). 3-8 metrics; distinct workloads, not the same
  number in two units. `better` must be right (`lower` for seconds/MB, `higher` for rps).
* **Sizing**: each workload ≤ ~60 s for a slow-but-reasonable implementation, ~1-10 s for a
  fast one; NFR sizes from SPEC.md / qa_notes.md when given. Use `budget_s=` and per-run
  `timeout=`. Scale every size with `p.scale` (`HARNESS_PERF_SCALE`, used by the self-check).
* Relative scoring is logarithmic (each 2x costs 2.5 points), so noise matters little - but
  keep repeats ≥ 3 for runs < 1 s and use the median (time_cli does).
* Start-up: median of ~5 runs on a trivial input (cli) or time-to-healthy (http) - a
  `resource` metric.

## Self-check

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/harness_selfcheck.py" harness --spec SPEC.md
# strongly recommended: a quick reference implementation written from the spec, OUTSIDE harness/
python3 "${CLAUDE_SKILL_DIR}/scripts/harness_selfcheck.py" harness --spec SPEC.md --subject /tmp/qa-ref/subject
(cd harness && PYTHONPATH=. python3 -m harness_lib.runner --tests tests --list)   # discovery only
```

It checks layout, compilation, stdlib-only imports, discovery, the JSON shapes, runs a
**do-nothing dummy subject** (everything must fail fast, nothing may be "measured"), optionally
your reference subject (everything should pass - each failure is a harness bug or an
ambiguity to relax), and requirement coverage/balance. Some tests legitimately pass against
the dummy (pure "fails cleanly" checks) - review the list, don't blindly change them.

The reference subject is a ~100-line implementation in Python (or shell) with a
`delivery.json` and `scripts/run.sh` - see `examples/uniqcount/reference_subject/`. Put it under
`/tmp`, never in `harness/` and never in `qa/plan/` outputs.

## Checklist

- [ ] every requirement id appears in TEST_PLAN.md and HARNESS.md (test ids / perf metric / exploratory)
- [ ] every test tagged with requirement ids and allowed tags; ids unique
- [ ] no assertion on unspecified behaviour; ambiguities accepted both ways and documented
- [ ] one property per test; no requirement dominates the test count
- [ ] absolute paths for every file argument; big inputs via files, not giant literals
- [ ] per-test `timeout=` sized for slow start-ups; whole suite fast against a correct build
- [ ] perf: metrics declared, runs validated, both kinds, sizes scale with `p.scale`, ≤ ~60 s each
- [ ] scripts copied from the example; both always write JSON (dummy run proves it)
- [ ] `harness_selfcheck.py` passes with no ERROR, warnings reviewed; reference subject 100 % green
- [ ] CHANGE_REQUEST.md has precise acceptance criteria
