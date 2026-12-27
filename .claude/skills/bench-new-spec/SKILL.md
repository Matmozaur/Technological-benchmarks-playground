---
name: bench-new-spec
description: Author a new agentic_bench spec under agentic_dev/specs/<name>/ - SPEC.md with a precise command-line interface and parseable FR/NFR/IR requirement lines, plus the shared black-box harness (acceptance tests and a stress workload, built on harness_lib) that QA runs against every build - then lint it and prove the harness against a quick reference implementation. Use when the user wants a new benchmark task.
argument-hint: "[short description of the program to specify]"
---

# New benchmark spec

A spec is `SPEC.md` (builders and QA see it), `harness/` (QA only: the shared
test suite every build is measured with) and optional `assets/` (sample inputs;
builders see them as `spec_assets/`). Request: `$ARGUMENTS`. Model it on
`agentic_dev/specs/log-analyzer/`; keep it small (5–10 requirements, about an
hour for a strong agent). Ask only about real blockers.

## 1. SPEC.md (machine-parsed)

```markdown
# <name> — <one-line purpose>

<2–4 sentences: what it does, for whom, at what scale.>

## Interface

- **kind**: `cli`
- `scripts/run.sh <exact invocation forms>`
<options table, input rules, exact output formats with ordering and tie-breaks,
 an exit-code table, what goes to stderr>

## Requirements

- **FR-1** (MUST) <one observable behaviour>.
- **IR-1** (MUST) Command-line syntax, exit codes and error behaviour exactly as defined.
- **NFR-1** (SHOULD) <measurable: N lines in < T s; memory bounded by ...>.
```

Rules: one bold id per line (`FR` functional, `NFR` performance/resources,
`IR` interface), priority in parentheses, never reuse an id. Every
requirement must be checkable black-box through `scripts/run.sh`: exact
formats, every error path, deterministic output, no language or library
names, nothing that needs network access. Examples must match the text byte
for byte. Don't mention the harness or hidden tests.

## 2. harness/ (written now, before any build)

```
harness/
├── HARNESS.md          what is covered and how (which requirement by which tests / perf metric)
├── run_acceptance.sh   copy from specs/log-analyzer/harness/ (only the spec name changes)
├── run_perf.sh         same; points at perf/perf_<name>.py
├── tests/_common.py    an oracle written from SPEC.md + lenient output parsers
├── tests/test_*.py     @test("area.case", requirements=["FR-1"]) functions using ctx.run(args, stdin=...)
└── perf/perf_<name>.py 3-5 metrics; declare each first, validate every timed run
```

- **One property per test**, so partial compliance earns partial credit. Check
  the exact output format in one dedicated test and parse leniently elsewhere.
  Group long lists of cases (malformed inputs, usage errors) into a few tests.
- **Assert only what the spec requires**; accept every reasonable reading of
  anything it leaves open. Never assert message wording or timing.
- **Errors**: exit code, empty stdout and a stderr message per case.
- **Perf**: `perf.time_cli(subject, args, repeats=3, validate=...)`; generate
  inputs with a seed and compute the expected output while generating; scale
  every size with `p.scale`; each workload should take at most a minute for a
  slow but reasonable implementation. Use kinds `performance` (wall time) and
  `resource` (peak RSS, memory growth, start-up). Start every metric's
  description with what it is in plain words ("read latency: 99th percentile
  of ..."): the report prints it. Program size is measured by the helper for
  every spec, so don't add it.
- **HTTP latency only at a fixed rate**: `perf.http_load(..., rate=N)` (open
  loop, same load for every build; pick N well below what a slow but reasonable
  build sustains). A back-to-back (closed-loop) load is for throughput only: its
  p99 rewards a slower server, which gets fewer requests and a shorter queue.
  The load runs in several processes: request callables may use only the index `i`.
- Look at `specs/log-analyzer/harness/` for working patterns, and at
  `agentic_dev/harness_lib/README.md` for the API.

**Open interface and implied requirements** (optional; model: `specs/meeting-rooms/`).
To let builders design the API, keep only how the program is started in `## Interface` and add
`harness/adapter_template.py`: each QA evaluator fills in an adapter for its build, the helper then runs
the shared suites through it, and API design counts in the design score. To test common sense, write the
spec like a ticket and list in `harness/HIDDEN.md` what a careful reader must conclude from it:
`- **HR-1** (MUST) text. [what in SPEC.md implies it]`, tests tagged `implied`. If you can't name what
implies a line, it is unfair: drop it or put it in SPEC.md.

## 3. Prove it (free, from the repo root)

```bash
python3 .claude/skills/bench-new-spec/scripts/lint_spec.py agentic_dev/specs/<name>
# a quick reference implementation in /tmp/<name>-ref (README.md + scripts/build.sh, test.sh, run.sh):
python3 .claude/skills/bench-new-spec/scripts/harness_selfcheck.py agentic_dev/specs/<name>/harness \
    --spec agentic_dev/specs/<name>/SPEC.md --subject /tmp/<name>-ref   # open interface: also --adapter <file>
```

The self-check runs a do-nothing subject (everything must fail fast) and your
reference (everything should pass; each failure is a harness bug or a spec
ambiguity to fix). Then plant a few realistic bugs in a copy of the reference
and check the suite catches each one. If the reference should stay as a test
fixture, put it in `agentic_dev/tests/fixtures/subjects/<name>_ref/` and add
it to `tests/test_spec_harnesses.py`.
