# Writing benchmark specs

A spec is the **entire input** of a benchmark run: every technology is built
from the same `SPEC.md` by a fully autonomous, one-shot agent, and a separate
QA agent that never reads the code tests every build **black-box** through
`scripts/run.sh` and grades it requirement by requirement. Any ambiguity in
the spec turns into noise in the scores, so specs are written like contracts.

The binding contracts are in [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md)
(§3.1 spec format, §5.1 delivery contract, §6 harness, §7 QA). This guide
explains how to write a spec that works well against them. Start from
[`_template/`](_template/), or let the operator plugin draft one with
`/agentic-bench:new-spec`.

## Available specs

| Spec | Kind | Reqs (MUST/SHOULD/MAY) | What it stresses |
| ---- | ---- | ---------------------- | ---------------- |
| [`smoke-wordfreq`](smoke-wordfreq/SPEC.md) | cli | 9 (5/3/1) | pipeline smoke test: tiny, cheap, fast |
| [`log-analyzer`](log-analyzer/SPEC.md) | cli | 24 (16/5/3) | exact parsing and validation, streaming over GBs with bounded memory, gzip, deterministic ordering, percentiles, time zones |
| [`url-shortener`](url-shortener/SPEC.md) | http | 25 (16/7/2) | REST API design, validation and status codes, open-redirect safety, persistence and crash durability, concurrent counters, cursor pagination |
| [`kv-store`](kv-store/SPEC.md) | http | 25 (16/8/1) | linearizable concurrency, CAS, atomic batches, TTL expiry, ordered scans, snapshots on SIGTERM, metrics, memory footprint |

## 1. Directory layout

```
specs/<kebab-name>/
├── SPEC.md        required   builders + QA   requirements and the external interface
├── assets/        optional   builders + QA   sample inputs / fixtures (builders see them as spec_assets/)
├── qa_notes.md    optional*  QA only         hidden edge cases, stress parameters, ONE change request
└── harness/       optional   QA only         pre-written shared harness; QA phase A (plan) is skipped
```

\* Strongly recommended for every non-smoke spec.

- **Information barrier.** Builders never see `qa_notes.md` or `harness/`.
  `SPEC.md` must not mention them, hint at hidden tests, or contain the change
  request.
- **`assets/`** is copied into each builder workspace (and QA directory) as
  `spec_assets/`. Refer to files as `assets/<file>` and say once that builders
  find them as `spec_assets/<file>`. Keep each file small (< 50 KB) and generate
  it deterministically (fixed seed) so it can be regenerated.
- **`harness/`** must follow ARCHITECTURE §6 exactly (`run_acceptance.sh`,
  `run_perf.sh`, `harness_lib/` copied verbatim, stdlib-only tests). Ship one
  when you want every run to use an identical, reviewed test suite (as the
  smoke spec does); otherwise QA phase A writes it from `SPEC.md` + `qa_notes.md`.
- A run freezes a copy of the whole directory (`runs/<id>/spec/`), so editing a
  spec never changes past runs.

## 2. SPEC.md structure

```markdown
# <name> — <one-line purpose>
<2–5 sentences: what it is, who uses it, the scale it must handle.>

## Interface
- **kind**: `cli`            ← or `http`; exact line shape, it is parsed
... the complete external contract (see §4) ...

## Requirements
- **FR-1** (MUST) ...
...

## Out of scope
<what builders must NOT spend time on>
```

Put the precise details (formats, tables, examples) in subsections of
*Interface* or in topic sections, and keep each requirement line a short,
checkable statement that points to them ("… exactly as defined in *Output*").

## 3. Requirement lines

The orchestrator (`agentic_bench/spec.py`) extracts requirements with

```
^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:—–-]?\s*(?P<text>.+)$
```

so every requirement is **one list item on one line**, outside code fences:

```markdown
- **FR-1** (MUST) Reads log lines from a file path or from stdin.
- **NFR-2** (SHOULD) Processing 1 GB of input peaks below 200 MB RSS.
```

| Prefix | Meaning | Typical content |
| ------ | ------- | --------------- |
| `FR` | functional | features, computations, state transitions |
| `IR` | interface | argument syntax, exit codes, status codes, JSON shapes, error bodies |
| `NFR` | non-functional | throughput, latency, memory, startup, determinism |
| `SR` | security | input validation, limits, injection / redirect / DoS resistance |
| `OR` | operability | configuration, signals and shutdown, health, metrics, logging, `--help` |

Rules:

- Always write the priority. It defaults to `MUST` when omitted, which hides mistakes.
- Number each prefix sequentially from 1; never reuse an ID (for duplicates
  only the first line counts). Use `FR-3.1` only for genuine sub-requirements.
- Any line of the form `- **XX-n** …` outside a code fence **is** a
  requirement. Do not use that shape for anything else (notes, examples), and
  put example requirement lines inside code fences.
- Text continues to the end of the line only: a wrapped continuation line is
  silently lost. Long requirements are fine as one long line.
- One cohesive behaviour per line. "Exit codes as defined in the table" is one
  behaviour; "parses dates and also supports gzip" is two.

**Priorities drive scoring.** The `requirements_completeness` category weights
each requirement MUST 3 / SHOULD 2 / MAY 1 and its QA status pass 1 / partial
0.5 / fail or not implemented 0 (`untestable` is excluded) — see
`rubric/rubric.toml`. Aim for **50–70 % MUST**: the MUSTs form a coherent core
any competent build can finish; SHOULD/MAY add the depth that separates
technologies. Sizes: smoke 5–10 requirements; standard 15–25 (≤ 35).

## 4. The Interface section

It must pin down the external contract so precisely that a QA agent can write
a technology-agnostic harness from it alone.

Common to both kinds:

- the exact `kind` line: `- **kind**: \`cli\`` or `- **kind**: \`http\``;
- everything goes through the delivery contract (ARCHITECTURE §5.1): builders
  expose the program via `scripts/run.sh`, never a technology-specific command;
- every input format, every output format byte-for-byte (separators, trailing
  newline, number formatting, key order significance), ordering **and
  tie-breaks**, empty-input behaviour, limits, and what is invalid.

**cli**: the full argument grammar (`--x V` and `--x=V`, `--`, `-` for stdin,
option/file order, repeated options), defaults and value ranges, stdin vs.
files, an exit-code table, what goes to stderr, and whether stdout stays
empty on errors (it should — partial output is hard to grade).

**http**:

- `scripts/run.sh` starts the server in the foreground on `$PORT` (default
  8080) and must `exec` it (or forward signals) so that `SIGTERM` reaches the
  server; say what happens on `SIGTERM` (graceful stop, exit code, time bound).
- `GET /health` → `200` once the server is ready (state loaded). Required.
- Configuration only through environment variables, with defaults. Persistent
  state lives only under a directory given by an env var (`DATA_DIR`), which is
  created if missing; say whether state must survive a graceful restart and/or
  `SIGKILL`.
- Every endpoint: method, path, request JSON shape (types, required/optional,
  `null` handling, unknown fields), response shape, every status code, the
  error body shape with machine-readable error codes, content types, body size
  limit, `404` for unknown routes and `405` for wrong methods.
- Concurrency semantics (atomicity, linearizability, counters that must not
  lose updates) and pagination guarantees under concurrent modification.
- Time-dependent output (timestamps, TTLs) cannot be byte-exact: give the
  format and let `qa_notes.md` state the tolerance.

## 5. Writing testable, unambiguous requirements

| Don't | Do |
| ----- | -- |
| "Handles invalid input gracefully." | "An unknown option is exit code 2 with one line starting with `error: ` on stderr and nothing on stdout." |
| "Fast enough for big files." | "Processes a 1 GB input (≈ 5 M lines) in under 120 s on 4 CPUs." |
| "Sorted by frequency." | "Sorted by count descending, then by key ascending in byte order." |
| "Validates URLs." | "Accepts exactly the URLs matching `<regex>` with port 1–65535; everything else is `422 invalid_url`." |
| "Returns an error if the item is missing." | "Unknown id → `404` with `{"error": {"code": "not_found", …}}`." |
| "Supports dates." | "Accepts exactly `YYYY-MM-DD` and `YYYY-MM-DDTHH:MM:SSZ`; anything else (including `2026-02-30`) is exit code 2." |
| "Uses a cache / is well structured." (internal, not observable) | Leave design quality to the QA review; specify only observable behaviour. |
| "Percentile of durations." | "Nearest-rank: `pK = v[ceil(K·n/100)]` of the ascending values" + a worked example. |

More rules:

- **Define every error path**: invalid usage, unreadable input, malformed
  records, oversize input, unknown routes and methods, conflicting requests.
  When several errors apply at once, define the precedence — or say that it is
  implementation-defined.
- **Say "implementation-defined" explicitly** wherever you deliberately leave
  behaviour open (e.g. repeated options, duplicate JSON keys, percent-encoded
  paths). QA then tolerates any non-crashing behaviour; list these again under
  "Ambiguities QA must tolerate" in `qa_notes.md`.
- **Regexes and grammars** must be portable: no look-arounds or
  back-references (several engines lack them), anchored, and say "the entire
  line/value must match". State encoding rules (UTF-8 validity, byte vs.
  character lengths, case sensitivity).
- **Determinism**: no unspecified ordering, no wall-clock-dependent output
  unless it is controllable or toleranced; specify rounding (or avoid floats).
- **Technology neutrality**: no language, library, framework, database or
  paradigm names; nothing that is trivial in one ecosystem but needs a
  third-party package in another unless that is the point; no network access at
  runtime. "An embedded database such as SQLite is allowed" is fine; "use SQLite"
  is not.
- **One-shot feasibility**: a strong agent should finish all MUSTs comfortably
  within the build budget (`config.toml [build.build]`: 300 turns / $25 by
  default). Standard specs target roughly 1–3 h of human-equivalent work.

### Worked examples are normative

Examples are the most valuable part of a spec and the most dangerous: builders
turn them into golden tests. **Compute every example with a script** — ideally
two independent ones — and paste the output verbatim; never type numbers by
hand. Re-verify after every edit of the format or the sample data. Prefer an
`assets/` sample with its expected outputs (as `log-analyzer` does with
`assets/sample.log` and `assets/sample.summary.{txt,json}`); for http specs,
replay the example session against a small model of the semantics and check
that ids, versions, counters and timestamps agree.

## 6. Sizing NFRs

- The sandbox is a container with **4 CPUs and 8 GB** (`config.toml [sandbox]`);
  each harness step times out after **20 min** (`[harness]`). Workloads must be
  generatable by the harness (stdlib Python, fixed seed) within that budget.
- Thresholds are **pass/fail floors that every mainstream technology can meet**
  with a sensible design (an interpreted language included). Differences
  between technologies are measured anyway: the `performance` and
  `resource_efficiency` categories score perf metrics *relative to the best
  build* (each 2× slower costs 2.5 points). So: generous thresholds, precise
  workloads.
- Quantify the workload completely: input size and shape, key cardinalities,
  concurrency, duration, key distribution, and what is measured (wall time,
  peak RSS, p95 latency).
- To test streaming / bounded memory, use a **doubling check** ("doubling the
  input with the same key sets raises peak RSS by less than 25 %") instead of
  an absolute number only.
- Latency is measured by a Python stdlib load generator: keep concurrency
  ≤ 64 and p95 thresholds ≥ ~20 ms so the client is not the bottleneck.
- Name the design trap you want to expose (unbounded buffers, O(n) per request,
  lost updates, lock contention) in `qa_notes.md`, not in `SPEC.md`.

## 7. qa_notes.md (hidden from builders)

```markdown
# QA notes — <name> (hidden from builders)
<how to use the worked examples as golden tests; setup hints (fresh DATA_DIR …)>

## Edge cases worth probing
<grouped by requirement: inputs allowed by the spec but easy to get wrong, with the expected result>

## Stress parameters
<exact workloads: sizes, cardinalities, concurrency, durations, what to measure; the doubling check>

## Ambiguities QA must tolerate
<every implementation-defined point, so QA does not penalise legal behaviour>

## Change request (extensibility probe)
<exactly one, see below>
```

- Write the **expected result** next to every edge case, and double-check it
  against the spec text (a wrong note produces a harness test that fails for
  everyone; calibration can exclude it, but it costs signal).
- Adversarial inputs: invalid encodings, NUL bytes, huge lines/bodies,
  decompression bombs, deeply nested JSON, boundary values (limit, limit + 1),
  races, kill -9 at awkward moments, corrupt state on disk.
- **Exactly one `## Change request (extensibility probe)` section.** QA phase A
  copies it into `CHANGE_REQUEST.md`, and every build's QA agent implements it in
  a scratch copy (`probe/`) to measure extensibility. A good change request:
  - is realistic (something a product owner would ask for next),
  - touches **several layers** (e.g. input parsing + validation + output, or
    API + storage + concurrency + metrics), so it rewards good modularity,
  - is not already required (or hinted) by `SPEC.md`,
  - is precise enough to test (formats, error codes, limits), and asks to
    update the delivered tests,
  - takes a competent developer familiar with the code **≤ ~1 h**.

## 8. Checklist before running a benchmark

- [ ] `## Interface` with the exact `kind` line; everything reachable through `scripts/run.sh`.
- [ ] Every requirement parses (see §9) with unique IDs and explicit priorities; 50–70 % MUST.
- [ ] Every requirement is black-box observable; no internal-quality wording.
- [ ] All formats, orderings, tie-breaks, error paths and limits are defined, or marked implementation-defined.
- [ ] Every example was produced by a script and re-verified after the last edit; referenced assets exist.
- [ ] NFRs quantified with workloads QA can generate in 20 min on 4 CPUs / 8 GB; thresholds pass for a sensible design in any mainstream technology.
- [ ] http: `PORT`, `GET /health`, `SIGTERM` behaviour, `exec` note, env-var configuration, `DATA_DIR`, persistence and concurrency semantics.
- [ ] Technology-neutral; no runtime network access.
- [ ] `SPEC.md` leaks nothing from `qa_notes.md`; `qa_notes.md` has edge cases with expected results, stress parameters, tolerated ambiguities and exactly one change request.
- [ ] Linter clean, `spec-reviewer` verdict "ready", and a cheap pipeline check (one technology, small model) only with the operator's explicit go-ahead — runs cost money.

## 9. Validating a spec (free)

From `agentic_dev/`:

```bash
# 1. Parse with the orchestrator's own parser: kind and every requirement
python3 -c "from agentic_bench.spec import load_spec; s=load_spec('specs/<name>'); print(s.kind, len(s.requirements)); [print(r.id, r.priority, r.text[:60]) for r in s.requirements]"

# 2. Nothing silently missed: the count must equal the number printed above
grep -cE '^\s*[-*]\s+\*\*[A-Z]{2,4}-[0-9]' specs/<name>/SPEC.md

# 3. Lint (interface completeness, vague wording, priority balance, assets, leakage)
python3 plugins/agentic-bench/skills/new-spec/scripts/lint_spec.py specs/<name>
```

If `kind` prints `None`, the `- **kind**: \`cli\`` line is missing or
malformed. If the grep count is higher than the parsed count, a requirement
line has a duplicate ID, has no text after the ID, or sits inside a code fence
(grep counts it, the parser ignores it). If requirements you expect are missing
altogether, check for missing bold markers or a lower-case prefix. Also read
the printed priorities: a misspelt priority such as `(must)` is not an error —
the line silently becomes `MUST` with `(must)` as part of its text. Then ask the `agentic-bench:spec-reviewer` subagent for an independent
review and apply its fixes.
