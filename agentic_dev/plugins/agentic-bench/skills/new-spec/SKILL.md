---
name: new-spec
description: Author a new agentic_bench requirements spec under agentic_dev/specs/<name>/ - SPEC.md with a precise ## Interface (cli or http) and parseable FR/NFR/IR/SR/OR requirement lines with MUST/SHOULD/MAY, plus a hidden qa_notes.md with edge cases, stress parameters and one change request - then lint it and validate it with the orchestrator's parser. Use when the user wants a new benchmark task/spec, or to turn a software idea into a black-box-testable spec.
argument-hint: "[short description of the program to specify]"
---

# New benchmark spec

A spec is the whole input to a benchmark run. The builders see only
`SPEC.md` (and `assets/`). QA additionally sees `qa_notes.md`. Every
requirement must be checkable **black-box**, through `scripts/run.sh`, by a
QA agent that never reads the code.

Request: `$ARGUMENTS`

## 1. Gather (ask only what you cannot decide)

If the request above is empty or vague, ask briefly for:

- what the program does and who uses it
- `cli` or `http`
- the aspects it should stress: parsing, exact formats, streaming or large
  inputs, concurrency, persistence, state machines, numeric precision
- the size: **smoke** (5–10 requirements, about $1–3 per technology) or
  **standard** (15–35 requirements, sized for one build of about 300 turns
  or $25)

When the request gives a description, draft first and ask only about real
blockers. Look at the existing specs for style and depth:
`ls agentic_dev/specs/`, `agentic_dev/specs/smoke-wordfreq/SPEC.md` and
`agentic_dev/specs/README.md`, if present.

## 2. Layout

```
agentic_dev/specs/<kebab-name>/
├── SPEC.md        required. Builders and QA see it.
├── qa_notes.md    recommended. QA only: hidden edge cases, stress parameters, ONE change request.
├── assets/        optional. Sample inputs and fixtures; builders see it as spec_assets/.
└── harness/       optional and advanced. A pre-written shared harness (ARCHITECTURE §6); QA phase A is then skipped.
```

## 3. SPEC.md format (machine-parsed, so follow it exactly)

```markdown
# <name> — <one-line purpose>

<2–5 sentences of context: what it does, for whom, scale.>

## Interface

- **kind**: `cli`                     <- or `http`; parsed by regex, keep this exact line shape
- Invocation (through the delivery contract): `scripts/run.sh [OPTIONS] [FILE]`
- Options: every flag, both `--x V` and `--x=V` forms if accepted, defaults, value ranges
- Input: file/stdin rules, encoding, line endings, size expectations
- Output: exact format per mode (stdout), ordering and tie-breaks, number formatting
- Exit codes: table of code -> meaning; what goes to stderr; stdout empty on error?

## Requirements

- **FR-1** (MUST) <one observable behaviour, testable through run.sh>.
- **FR-2** (SHOULD) ...
- **IR-1** (MUST) Exit codes and error behaviour exactly as defined in *Exit codes*.
- **NFR-1** (SHOULD) <measurable: e.g. 200 MB input in < 20 s with < 200 MB RSS on 4 CPUs>.
- **SR-1** (MUST) <input validation / path traversal / resource limits>.
- **OR-1** (MAY) <operability: logging to stderr, --version, config via env>.
```

For **http**, the Interface section instead lists:

- the line `- **kind**: \`http\``
- that the server listens on `$PORT` (default 8080) via `scripts/run.sh`
  and stops on SIGTERM
- `GET /health` -> `200` once the server is ready (required)
- every endpoint: method, path, request JSON shape with types and limits,
  response JSON shape, every status code and an error body shape such as
  `{"error": "<message>"}`, and content types
- semantics under concurrency (atomicity, ordering), persistence (where, and
  whether it survives a restart, e.g. `$DATA_DIR`), limits (body size, ids)

Requirement-line rules. The orchestrator regex is
`^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:—–-]?\s*(?P<text>.+)$`.

- One line per requirement, outside code fences. The ID is bold.
- The priority goes in parentheses and defaults to MUST, but always write it.
- The prefixes are `FR` functional, `NFR` non-functional (performance and
  resources), `IR` interface, `SR` security and `OR` operability.
- Never reuse an ID. Number each prefix sequentially. Use `FR-3.1` only for
  true sub-requirements.

## 4. Writing rules (what makes a spec benchmark-grade)

- **Black-box testable.** Each requirement names an observable effect: an
  output, an exit code, a status code or a timing. Avoid "clean code" or
  "well structured" (QA judges those through the rubric anyway).
- **Unambiguous.** Give exact formats, separators, ordering and tie-breaks,
  rounding, case rules, empty-input behaviour and what counts as invalid.
  Examples are normative, so they must agree with the text, byte for byte.
- **Every error path defined**: invalid usage, missing files, malformed
  input, oversize input, unknown routes and methods.
- **Deterministic.** No wall-clock output unless it is controllable (for
  example `--now`), and no unspecified ordering.
- **Measurable NFRs**, feasible in the sandbox (4 CPUs, 8 GB, and harness
  steps time out after 20 min). Give inputs and thresholds that QA can
  generate.
- **Technology-neutral.** No language, library, framework or paradigm
  names, and nothing that is trivial in one ecosystem but needs a
  third-party package in another unless that is the point. Never require
  network access at runtime.
- **Balanced priorities.** Make roughly 50–70% MUST and the rest
  SHOULD/MAY, so completeness scores separate the technologies.
- **One-shot feasible.** A strong agent should be able to finish the MUSTs
  well within the build budget. Leave the depth to SHOULD/MAY.

## 5. qa_notes.md (hidden from builders)

```markdown
# QA notes (hidden from builders)

## Edge cases worth probing
- <inputs / sequences that are allowed by the spec but easy to get wrong; each error path>

## Stress parameters
- <concrete sizes, concurrency levels, durations, expected memory behaviour>

## Change request (extensibility probe)
<ONE realistic feature, 1–2 paragraphs, precise enough to test, touching 2+ parts of a
typical design (parsing + output, or API + storage). Not already required by SPEC.md.>
```

Never mention `qa_notes`, hidden tests or the change request in `SPEC.md`,
and never copy lines from `qa_notes.md` into it.

## 6. Validate (free, run from `agentic_dev/`)

```bash
cd agentic_dev
python3 "${CLAUDE_SKILL_DIR}/scripts/lint_spec.py" specs/<name>        # exit 1 on errors
python3 -c "from agentic_bench.spec import load_spec; s = load_spec('specs/<name>'); print(s.name, s.kind, len(s.requirements), 'requirements'); [print(f'  {r.id:<7} {r.priority:<6} {r.text[:70]}') for r in s.requirements]"
```

The linter wraps the orchestrator's own parser and adds checks for
interface completeness, duplicate or unparseable requirement lines, vague
wording, priority balance, asset references and leakage of hidden notes.
Fix every ERROR, and fix the warnings unless there is a reason not to.

Then get an independent review. Use the Agent tool with the `spec-reviewer`
subagent of this plugin (`agentic-bench:spec-reviewer`), passing the spec
directory. Apply its concrete fixes and re-run both commands.

## 7. Finish

Report the spec path, the counts by kind and priority, the lint result and
the reviewer's verdict. Suggest a cheap pipeline check, for example
`/agentic-bench:run-benchmark` with the spec, 1–2 technologies and a small
model. **Do not start a run yourself**: runs cost money and need the user's
explicit go-ahead.
