---
name: bench-qa-stress-testing
description: Load, scale and resource testing of a delivered cli or http program beyond the shared harness - input-size scaling (1x/4x/16x with time and memory exponents), concurrency and fixed-rate latency for http, soak tests for memory growth, start-up/footprint measurement, and checking SPEC.md NFRs - with bundled scripts gen_input.py (deterministic large inputs), scaling.py (scaling exponents) and loadgen.py (http load generator with latency percentiles and server RSS sampling). Use when assessing performance, scalability or resource efficiency of the build in subject/.
argument-hint: "[focus: scaling|http-load|soak|footprint]"
---

# Stress, scale and resource testing

The harness already produced comparable numbers (`harness_results/perf.json`) - the
orchestrator turns those into relative scores. Your job is what a single number misses:
**how** the build behaves as load grows (linear? flat memory? tail latency? errors under
concurrency? leaks over time?) and whether it meets the NFRs in SPEC.md.

Scripts (stdlib): `${CLAUDE_SKILL_DIR}/scripts/` - `gen_input.py`, `scaling.py`, `loadgen.py`.

## Ground rules

* Never modify `subject/`; run from a copy (`cp -a subject /tmp/qa/perf/`) or read-only from
  `subject/`. Inputs go to `/tmp/qa/...` (they can be GBs - delete them when done; check
  `df -h /tmp` first).
* Time-box: every run has a timeout; whole session ≤ ~20-30 min of measurements.
* Measure one thing at a time; nothing else heavy in parallel. Report the machine
  (`nproc`, `free -m`) with the numbers. Repeat short runs (≥ 3) and use the median.
* A measurement of a failing run is not a measurement: check the exit code / error rate and
  sanity-check the output every time.
* Kill only processes you started (`kill -- -PGID`); never `pkill` by name.

## Inputs - gen_input.py

```bash
G="python3 ${CLAUDE_SKILL_DIR}/scripts/gen_input.py"
$G --kind words --size 200M --unique-words 50000 --seed 1 --out /tmp/qa/w200.txt --stats   # exact total/unique/top10
$G --kind words --size 64M --unique-words 2000000 --out /tmp/qa/many_unique.txt            # memory ~ unique words
$G --kind repeat --token hello --size 1G --out /tmp/qa/one_word.txt                         # memory must stay flat
$G --kind token --size 50M --out /tmp/qa/huge_token.txt                                     # one 50 MB word
$G --kind log --size 100M --malformed-rate 0.01 --out /tmp/qa/app.log                       # also jsonl, csv, binary
$G --kind words --size 10M --out - | bash subject/scripts/run.sh                            # stream to stdin
```

Same arguments -> identical bytes (`--sha256`). `--stats` gives exact counts, so you can
verify the subject's output on a 200 MB input. Generation runs at ~100 MB/s for words
(the 2M-unique vocabulary takes ~10 s and ~0.5 GB RAM).

## CLI input-size scaling - scaling.py

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/scaling.py" --sizes 16M,64M,256M --kind words --unique-words 50000 \
    --repeats 2 --timeout 300 --out evidence/performance-tester/scaling_words.json \
    -- bash subject/scripts/run.sh {input}          # omit {input} to feed the file on stdin
```

Output per size: wall (median/min), peak RSS, throughput MB/s, exit codes; plus
`time_exponent` (log-log slope: ~1.0 linear, 1.15-1.4 slightly superlinear, > 1.4
superlinear) and `rss_exponent` (< 0.2 flat = streaming, 0.2-0.8 sublinear, > 0.8 proportional
to input = buffers everything), and `rss_growth_mb_per_100mb_input`. Also run it with
`--kind repeat` (flat memory expected for any streaming design) and with many unique keys
(memory proportional to the *state* is fine; proportional to the *input* is not, when the spec
asks for streaming). Startup-dominated tiny inputs bend the curve: start at ≥ 8-16 MB.

Start-up and footprint:

```bash
R="python3 ${CLAUDE_SKILL_DIR}/../bench-qa-blackbox-testing/scripts/run_case.py"
for i in 1 2 3 4 5; do $R --stdin-text 'a' -- bash subject/scripts/run.sh | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d["duration_s"],d["peak_rss_kb"])'; done
du -sh subject; du -sh subject/* 2>/dev/null | sort -h | tail -5    # artifact + dependency footprint
python3 -c 'import json; print(json.load(open("harness_results/summary.json"))["build"])'   # clean build time
```

## HTTP load - loadgen.py

```bash
L="python3 ${CLAUDE_SKILL_DIR}/scripts/loadgen.py"
# closed loop, increasing concurrency: where does throughput stop growing / p99 explode?
for c in 1 8 32 128; do $L --url http://127.0.0.1:$P/items/1 --concurrency $c --duration 15 --warmup 2 \
   --out evidence/performance-tester/get_c$c.json; done
# writes with unique bodies ({n} sequence, {worker}, {rand}), expected status
$L --url http://127.0.0.1:$P/items --method POST --json --body '{"name":"n{n}","qty":{rand}}' \
   --expect-status 201 --concurrency 32 --duration 15
# open loop at a fixed offered rate (latency without coordinated omission) - compare at equal load
$L --url http://127.0.0.1:$P/items --rate 500 --concurrency 64 --duration 30
# mixed workload + server memory over time (soak): mix.json = [{"method":"GET","path":"/items","weight":8},
#   {"method":"POST","path":"/items","body":{"name":"x{n}"},"weight":2,"expect":"201"}]
$L --url http://127.0.0.1:$P --mix mix.json --concurrency 16 --duration 300 --rss-pid $(cat srv.pid)
```

Read: `rps`, `error_rate` (> 1 % = not a valid throughput measurement - report the errors),
`latency_ms.p50/p95/p99/max`, `status`, `error_kinds`, per-second `timeline` (degradation,
GC pauses, stalls), `rss_kb_start/peak/end` and `rss_slope_kb_per_min` (steady growth under a
steady load that does not store data = leak suspicion; growth on a write workload is expected
if the spec stores data - compare to the data volume). `client_cpu_bound: true` means the
Python client is the bottleneck: compare latency at a fixed `--rate` instead of max rps.
p50 ≈ 40 ms on a trivial endpoint with keep-alive but ~1 ms with `--no-keepalive` is the
Nagle/delayed-ACK pattern (the server writes headers and body separately without
TCP_NODELAY) - a real latency defect (minor/major per NFR), not a client artefact.

Also: SIGTERM during load (`kill -TERM <pid>` while loadgen runs): the server should stop
accepting, finish or fail in-flight requests cleanly and exit within ~10 s; data written
before must survive a restart if the spec promises persistence.

## Comparing to SPEC NFRs

Map each NFR to one measurement with the NFR's own parameters (size, concurrency,
threshold). The sandbox is the reference machine (note `nproc`). Verdict: `pass` with
margin, `pass` marginal (< 20 % headroom: say so), `fail` (by how much: < 2x is minor, > 2x major,
unbounded growth / crash under the NFR load critical). Record NFR requirement status in your
findings so the lead can set `requirements[].status`.

## Recording results

`tests_performed` entries (`kind`: `performance`, `stress`, `concurrency`; `result`: `pass`,
`fail`, `warn`, `info` for pure measurements):

```json
{"name": "input scaling 16/64/256 MB", "kind": "performance", "result": "pass",
 "details": "time_exponent 1.02 (linear), rss_exponent 0.03 (flat); 256 MB in 4.1 s; evidence/performance-tester/scaling_words.json"}
{"name": "GET /items c=128", "kind": "stress", "result": "fail",
 "details": "rps 850, error_rate 7.4 % (connect resets), p99 2.3 s; evidence/performance-tester/get_c128.json"}
```

Issues use categories `performance` (speed, scaling, tail latency, concurrency collapse) or
`resource_efficiency` (memory growth, leaks, start-up, footprint), with the numbers and the
evidence file. Do not score - the lead combines your findings with the harness metrics.
