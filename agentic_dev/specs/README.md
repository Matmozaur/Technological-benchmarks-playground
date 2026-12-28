# Writing benchmark specs

A spec is the **entire input** of a run. Every technology is built from the same
`SPEC.md` by a one-shot agent nobody answers. QA then tests every build black-box
through `scripts/run.sh` with the spec's shared harness. Any ambiguity becomes noise
in the scores, so write specs like contracts. Binding formats:
[`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md) §3.1 (spec), §5.1 (delivery), §6 (harness).
`/bench-new-spec` drafts a spec with you.

**Specs are not versioned.** Everything here except this README is gitignored, so
specs (and their hidden harnesses) stay local. To version one, add an exception
such as `!agentic_dev/specs/log-analyzer/` to the root `.gitignore`. Tests that
need a spec skip when it is absent.

## Available specs

| Spec | Requirements | What it stresses |
| --- | --- | --- |
| [`smoke-wordfreq`](smoke-wordfreq/SPEC.md) | 9 | tiny and cheap: checks the pipeline end to end |
| [`log-analyzer`](log-analyzer/SPEC.md) | 7 + 5 implied | a short ticket for a CLI: the builder designs the command line and output (QA writes an adapter); broken lines, aggregation, percentiles, JSON, errors a script can check, 1M lines with bounded memory |
| [`meeting-rooms`](meeting-rooms/SPEC.md) | 8 + 14 implied | a vague ticket: the builder designs the API and works out the implied rules (hidden, `harness/HIDDEN.md`); crash-safe persistence, a slow, rate-limited, flaky upstream, safe retries, concurrency, restart time |
| [`team-chess`](team-chess/SPEC.md) | 10 + 10 implied | chess for eight players in teams of two on a 384-square cross: exact game rules, open API; legal-move generation, players and teams going out, seats nobody else can play, crash-safe games, 1,000 games at once |

## Layout

```
specs/<kebab-name>/
├── SPEC.md        builders + QA   interface and requirements
├── assets/        builders + QA   optional small fixtures (builders see them as spec_assets/)
└── harness/       QA only         required: shared acceptance suite + stress workload
```

Builders never see `harness/`; `SPEC.md` must not mention it. A run freezes a copy
of the spec (`runs/<id>/spec/`), so editing a spec never changes past runs.

## SPEC.md

```markdown
# <name> — <one-line purpose>
<2–5 sentences: what it is, the scale it must handle.>

## Interface
- **kind**: `cli`            ← parsed; or `http`
<complete external contract: arguments, input and output formats byte for byte,
ordering and tie-breaks, empty input, every error path, an exit-code table>

## Requirements
- **FR-1** (MUST) Short, checkable statement that points to the details ("… exactly as defined in *Output*").
- **NFR-1** (SHOULD) Quantified: "1,000,000 lines in under 10 s; memory bounded by distinct values".

## Out of scope
```

Ids are `FR-*`, `NFR-*`, `IR-*` (interface); priorities `MUST`, `SHOULD`, `MAY`.
Keep a spec small: 5–10 requirements cover a lot when the Interface section is precise.

## Rules for testable requirements

| Don't | Do |
| --- | --- |
| "Handles invalid input gracefully." | "An unknown option is exit code 2, one line on stderr, nothing on stdout." |
| "Fast enough for big files." | "1,000,000 lines in under 10 s." |
| "Sorted by frequency." | "By count descending, then key ascending in byte order." |
| "Percentile of durations." | "Nearest-rank: `pK = v[ceil(K·n/100)]`" + a worked example. |

* Every error path is defined, or explicitly called implementation-defined.
* Deterministic output only: no unspecified ordering or float formatting.
* Technology-neutral: no language, library or framework names, no network at run time.
* Worked examples are normative: **compute them with a script**, never by hand.
* Performance thresholds are generous floors any mainstream technology can meet;
  differences are scored relative to the best build anyway. Use a doubling check for
  bounded memory.

## The harness

Write it from `SPEC.md` alone (ARCHITECTURE §6): `run_acceptance.sh`, `run_perf.sh`,
`tests/*.py` on `harness_lib`, a `perf/` workload that validates its own output, and
`HARNESS.md` mapping requirements to tests. Copy the structure of
`log-analyzer/harness/`. Tests must check exact output wherever the spec is exact, and
tolerate whatever the spec leaves open.

### Vague on purpose

The rules above are for precise specs. `meeting-rooms` breaks them deliberately, to measure judgement:
no API is defined (each evaluator writes an adapter from `harness/adapter_template.py`) and what the
ticket only implies is listed in `harness/HIDDEN.md` for QA. See ARCHITECTURE §6.0 and §7.1.

## Validating (free)

From `agentic_dev/`:

```bash
python3 ../.claude/skills/bench-new-spec/scripts/lint_spec.py specs/<name>
python3 ../.claude/skills/bench-new-spec/scripts/harness_selfcheck.py specs/<name>/harness --spec specs/<name>/SPEC.md --subject <reference impl dir>
```

Then prove the harness: a quick reference implementation must pass everything, and
planted bugs must fail the tests aimed at them. `tests/test_spec_harnesses.py` does
exactly this for the shipped specs, so add yours there.
