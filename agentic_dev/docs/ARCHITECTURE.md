# agentic_dev — architecture & contracts

This is the single source of truth for how the agentic-development benchmark is
wired together. Every component (workflow skills, subagents, hooks, prompts,
helper, harness library, specs, Docker image) is written against the contracts
below. If you change a contract, update this file in the same change.

## 1. What is being measured

> *How well does technology X support **fully autonomous, one-shot** software
> development by an AI agent?*

The benchmark is a **Claude Code workflow**, not a separate program: you run it
from a Claude Code session with two slash commands. Given **one requirements
spec** and **N technologies**:

1. **Build** (`/bench-run <spec> <techs…> model=<m>`): the session becomes the
   orchestrator and starts one `bench-builder` subagent per technology, in
   parallel. Each builder works alone in its own workspace, in one shot, from an
   identical brief. It may extend its own tooling (workspace skills, packages,
   helper subagents) while building.
2. **QA** (`/bench-qa <run_id> model=<m>`): started separately, ideally in a
   fresh session with a *different* model. A `bench-qa-planner` subagent writes
   one technology-agnostic black-box harness from the spec, never seeing any
   implementation. The helper runs it deterministically against every build
   after a clean rebuild. Then one `bench-qa-evaluator` subagent per technology
   explores (invalid input, weird behaviour, stress), reviews the design and
   tries a change request, and writes a scorecard (0–10 per category, with
   evidence). A `bench-qa-calibrator` subagent compares all scorecards side by side.
3. **Score & report**: the helper (`python3 -m agentic_bench finalize`)
   aggregates objective metrics (tokens, agent efficiency, harness pass rate,
   performance numbers) and QA judgements into per-category scores, weighted
   overall scores (several profiles) and a Markdown report with charts.

Everything that must be identical for every technology, or measured rather than
judged, is done by the **helper** (`agentic_bench/`, stdlib Python, never calls a
model); everything that needs judgement is done by **subagents**; the
orchestrating session only connects the two and passes prompts verbatim.

```
 /bench-run  ─► helper init ─► bench-builder × N (parallel, background) ─► helper record-build
 /bench-qa   ─► A.  bench-qa-planner (spec only)       ─► helper plan-done
             ├► B0. helper harness (clean rebuild + shared harness, sequential, no LLM)
             ├► B.  bench-qa-evaluator × N ─► scorecard.json ─► helper eval-done (+ repair loop)
             ├► C.  bench-qa-calibrator    ─► calibration.json ─► helper calibrate-done
             └► helper finalize ─► scores.json, report/report.md
```

## 2. Directory layout

```
.claude/                                   # repository root: what Claude Code loads
├── skills/bench-run, bench-qa             # the workflow (user-invoked slash commands)
├── skills/bench-results, bench-new-spec, bench-add-technology
├── skills/bench-builder-*                 # builder toolkit, preloaded into bench-builder
├── skills/bench-qa-*                      # QA toolkit, preloaded into the QA subagents
├── agents/bench-builder.md, bench-qa-planner.md, bench-qa-evaluator.md,
│   bench-qa-calibrator.md, bench-qa-{adversarial-tester,performance-tester,
│   code-reviewer,extensibility-prober}.md, bench-spec-reviewer.md
└── hooks/bench_guard.py                   # information barriers (agent-scoped PreToolUse)
    hooks/bench_delivery_gate.py           # builder stop gate (agent-scoped Stop)
    hooks/protect_results.py               # no hand edits of measured outputs (project-wide)

agentic_dev/
├── CLAUDE.md / README.md / Makefile / config.toml
├── docs/ARCHITECTURE.md                   # this file
├── agentic_bench/                         # helper (Python ≥3.11, stdlib only)
│   ├── cli.py, workflow.py                # `python3 -m agentic_bench <step>`: JSON in/out
│   ├── config.py, layout.py, util.py, spec.py, technologies.py
│   ├── delivery_rules.py                  # delivery contract checks (§5.1)
│   ├── sandbox.py, harness.py             # phase B0 execution (docker or local)
│   ├── scorecard.py, scoring.py, report.py
├── harness_lib/                           # shared black-box harness library (§6.1)
├── prompts/                               # brief templates (builder_*, qa_*)
├── rubric/{RUBRIC.md, rubric.toml, scorecard.schema.json}
├── specs/<name>/{SPEC.md, qa_notes.md?, assets/?, harness/?}
├── technologies/<id>.toml
├── docker/{Dockerfile, README.md}         # toolchains + Claude Code (`make shell`, B0 sandbox)
├── tests/                                 # unittest suite (simulated subagents, no model calls)
├── runs/                                  # gitignored: measured outputs, written by the helper only
└── work/                                  # gitignored: where the subagents work
```

## 3. Inputs

### 3.1 Spec directory — `specs/<name>/`

| File          | Visible to         | Required | Purpose |
| ------------- | ------------------ | -------- | ------- |
| `SPEC.md`     | builders, QA       | yes      | Requirements with IDs, the external interface contract, NFRs |
| `assets/`     | builders, QA       | no       | Sample inputs / fixtures referenced by SPEC.md |
| `qa_notes.md` | QA only            | no       | Hidden edge cases, stress parameters, change requests for the extensibility probe |
| `harness/`    | QA only            | no       | Pre-written shared harness (see §6). If present, QA phase A is skipped |

**Requirement lines** in `SPEC.md` must use this exact form so they can be
parsed (`spec.py`, regex `^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:—–-]?\s*(?P<text>.+)$`):

```markdown
- **FR-1** (MUST) The CLI reads log lines from a file path or stdin.
- **NFR-2** (SHOULD) Processing 1 GB of input uses < 200 MB RSS.
```

ID prefixes: `FR` functional, `NFR` non-functional, `IR` interface, `SR`
security, `OR` operability. Priority defaults to `MUST` when omitted.

`SPEC.md` must contain an `## Interface` section that pins down the external
contract precisely enough for black-box testing: `kind` (`cli` or `http`),
CLI arguments / exit codes / output formats, or HTTP endpoints / status codes /
JSON shapes, and for `http` a `GET /health` endpoint returning 200 when ready.

### 3.2 Technology profiles — `technologies/<id>.toml`

```toml
id = "python"                 # must equal the file name; used in paths
label = "Python 3.12"         # human readable
hints = """                   # neutral, factual; appended to the builder prompt
Python 3.12 is on PATH as python3; pip and uv are available. Third-party
packages from PyPI are allowed.
"""
setup = ""                    # optional shell, run as root in the sandbox before build AND before QA
check = "python3 --version"   # used by `doctor` to verify the toolchain
```

Any technology string without a profile is still accepted: label = id, hints =
`"Implement it in <id>."`, no setup. Hints must stay minimal and symmetric
across technologies — they must not coach one technology more than another.

### 3.3 Configuration — `config.toml`

Default models (`build.model`, `qa.model`), parallelism, harness sandbox and
timeouts, and the rubric path live in `config.toml`; the helper accepts
`--set section.key=value` (value parsed as TOML, falling back to string).
Per-agent turn limits are the `maxTurns` of the agent definitions in
`.claude/agents/`.

## 4. Run layout

`run_id` = `YYYYmmdd-HHMMSS-<spec-name>` unless given. Each run has two trees:

```
runs/<run_id>/                       # OUTPUTS: written only by the helper; hook-protected
├── run.json                         # run metadata (§4.1)
├── spec/                            # frozen copy of the spec dir (incl. hidden files)
├── builds/<tech>/build.json         # §4.3
├── qa/
│   ├── plan/{harness/, TEST_PLAN.md, CHANGE_REQUEST.md}
│   ├── <tech>/{harness_results/, scorecard.json, QA_REPORT.md, evidence/,
│   │           probe_diff.json, qa.json}
│   └── calibration/calibration.json
├── scores.preliminary.json          # scoring before calibration
├── scores.json                      # final scores (§9)
└── report/{report.md, report.json, *.png}

work/<run_id>/                       # AGENT WORK AREAS (paths.work_dir)
├── builds/<tech>/{BRIEF.md, workspace/}
├── qa/plan/{BRIEF.md, SPEC.md, qa_notes.md, spec_assets/, harness/, TEST_PLAN.md, …}
├── qa/<tech>/{BRIEF.md, subject/, probe/, harness/, harness_results/, evidence/, …}
├── qa/calibration/{BRIEF.md, scorecards/, qa_reports/, harness_results/, …}
└── ../.guard/<agent_id>.json        # bench_guard claims (which run/tech an agent owns)
```

The helper copies agent outputs from `work/` to `runs/` (`plan-done`, `harness`,
`eval-done`, `calibrate-done`); scoring and the report read `runs/` only.
`layout.py` resolves every path; nothing else hard-codes run paths.

### 4.1 `run.json`

```json
{
  "schema_version": "2.0",
  "run_id": "20261225-101500-log-analyzer",
  "created_at": "2026-12-25T10:15:00+00:00",
  "spec": {"name": "log-analyzer", "source": "/abs/path/specs/log-analyzer",
           "requirements": [{"id": "FR-1", "priority": "MUST", "text": "..."}]},
  "technologies": [{"id": "python", "label": "Python 3.12", "has_profile": true}],
  "build": {"model": "opus", "status": {"python": "succeeded"}},
  "qa":    {"model": "sonnet", "started_at": "...",
            "status": {"plan": "succeeded", "harness:python": "succeeded",
                       "python": "succeeded", "calibration": "succeeded"}}
}
```

Status values: `pending | running | succeeded | failed | budget_exceeded |
needs_repair | skipped`.

### 4.2 Execution environments

* **Subagents** run wherever the Claude Code session runs. Recommended:
  `make shell` (Claude Code inside the `agentic-bench` image, repo mounted at
  `/repo`, `AGENTIC_BENCH_IN_IMAGE=1`): identical toolchains for everyone,
  sudo, nothing outside the mounted repo is reachable. On the host, builders
  use the host's toolchains and are told not to use sudo. The environment text
  in every brief (`{{SANDBOX_NOTES}}`) comes from `sandbox.environment_notes()`.
* **Phase B0** (`sandbox.mode`, default `auto`): a fresh `agentic-bench`
  container per technology when Docker and the image are usable (host
  sessions), otherwise local execution (e.g. inside the image). The profile
  `setup` runs as root in the container first.

### 4.3 `build.json`

Written by `record-build` from the delivery check and the subagent's
completion notice (`total_tokens`, `tool_uses`, `duration_ms`):

```json
{
  "schema_version": "2.0",
  "technology": "python",
  "status": "succeeded",                 // succeeded = subagent completed AND delivery valid
  "agent_status": "completed",           // completed | failed | stopped | max_turns | error
  "model": "opus",
  "workspace": "/abs/agentic_dev/work/<run>/builds/python/workspace",
  "totals": {"total_tokens": 0, "tool_calls": 0, "wall_clock_s": 0,
             "num_turns": null, "total_cost_usd": null},
  "delivery_valid": true,
  "delivery_problems": [],               // hard problems (§5.1)
  "delivery_warnings": [],               // soft problems + warnings (§5.1)
  "artifacts": {"files": 0, "loc_total": 0, "loc_by_ext": {".py": 0}, "test_files": 0},
  "extensions": {"skills_added": [], "agents_added": [], "mcp_servers": [],
                 "plugins_enabled": [], "declared": []}
}
```

`qa/<tech>/qa.json` records the evaluator's usage the same way.

## 5. Build phase (`/bench-run`)

1. `agentic_bench init --spec S --tech T… --model M`: freezes the spec, writes
   `run.json`, and per technology seeds `work/<run>/builds/<tech>/workspace/`
   (`SPEC.md`, `spec_assets/`, git baseline "seed"; never `qa_notes.md` or
   `harness/`) and renders `BRIEF.md` from `prompts/builder_rules.md` +
   `builder_prepare.md` + `builder_build.md`. It prints, per technology, the
   exact `agent_prompt` (WORKSPACE, BRIEF and REPO paths plus one fixed
   paragraph).
2. The orchestrating session starts one `bench-builder` subagent per technology
   (Agent tool, `model` = the builder model, `run_in_background`, at most
   `build.max_parallel` at once) with that prompt verbatim. The builder does
   Step 1 (read the spec, check the toolchain, decide on self-extension, write
   `PLAN.md`) and Step 2 (implement, test, verify a clean copy, write the
   delivery) in one go. Preloaded skills: `bench-builder-*`.
3. Isolation: `bench_guard.py builder` (agent-scoped PreToolUse) keeps the
   builder inside its own workspace: other builds, QA material, `runs/`,
   `specs/` and the rubric are refused (§4, claims). `bench_delivery_gate.py`
   (agent-scoped Stop) refuses to let it finish while the delivery contract is
   unmet, at most 3 times.
4. Self-extension inside a subagent: workspace skills (`.claude/skills/` in the
   workspace), language tools and packages, system packages (with sudo, in the
   image), general-purpose helper subagents if the Agent tool is available.
   MCP servers and plugins can't be loaded into a running subagent.
5. `agentic_bench record-build <run> <tech> --status … --tokens … --tool-uses …
   --duration-ms …`: delivery check (§5.1), LOC, extensions → `build.json`.

### 5.1 Delivery contract (what every build must leave in its workspace)

```
workspace/
├── delivery.json        REQUIRED
├── README.md            REQUIRED  how to build/run/test + design overview
├── DELIVERY.md          REQUIRED  requirement checklist (ID → status → where implemented / tested),
│                                  design decisions, known limitations, extensions used
├── scripts/setup.sh     OPTIONAL  idempotent system setup, run as root in a FRESH sandbox before build
├── scripts/build.sh     REQUIRED  non-interactive build from a clean checkout (deps + compile); exit 0 = ok
├── scripts/test.sh      REQUIRED  runs the delivered automated tests; exit 0 iff all pass
└── scripts/run.sh       REQUIRED  runs the program. cli: forwards "$@", stdin/stdout/stderr and exit code.
                                   http: starts the server in the foreground on $PORT (default 8080), stops on SIGTERM
```

All scripts are invoked as `bash scripts/<name>.sh` with cwd = the workspace
root (or a copy of it), so they must use paths relative to their own location
(`cd "$(dirname "$0")/.."`).

`delivery.json`:

```json
{
  "schema_version": "1.0",
  "technology": "go",
  "kind": "cli",                                  // "cli" | "http" — must match SPEC.md ## Interface
  "setup": "scripts/setup.sh",                    // or null
  "build": "scripts/build.sh",
  "test":  "scripts/test.sh",
  "run":   "scripts/run.sh",
  "http":  {"port_env": "PORT", "default_port": 8080, "healthcheck_path": "/health"},  // null for cli
  "requirements": {"FR-1": "done", "FR-2": "partial", "NFR-1": "not_done"},
  "known_limitations": ["..."],
  "extensions_used": ["skill:foo", "mcp:bar"]
}
```

Validation rules live in one place, `agentic_bench/delivery_rules.py`
(`check_workspace()`), shared by the builder's stop gate, the
`bench-builder-delivery-contract` skill script and `record-build`.

* **Hard problems** fail the delivery (`delivery_valid = false`, build status
  `failed`; QA still runs — a half-delivered build is still graded):
  `delivery.json` missing / invalid JSON / not an object; `kind`, `build`, `test`,
  `run` missing; `kind` not `cli|http` or different from SPEC.md's interface kind;
  a referenced script missing or outside the workspace; `kind = http` without an
  `http` object; `README.md` or `DELIVERY.md` missing.
* **Soft problems** (`soft_problems`): `README.md` / `DELIVERY.md` ≤ 200 bytes,
  `DELIVERY.md` not mentioning every requirement ID. The stop gate enforces them,
  but `record-build` records them in `delivery_warnings` only (QA grades them
  under `operability`).
* **Warnings**: missing optional `delivery.json` fields (`schema_version`,
  `technology`, `requirements` entries, list types), missing `EXTENSIONS.md`.

The rules live in `agentic_bench/delivery_rules.py`. The builder's stop gate
(`.claude/hooks/bench_delivery_gate.py`) applies them and blocks the builder
from finishing while hard or soft problems remain (at most 3 times per
workspace, `AGENTIC_BENCH_DELIVERY_MAX_BLOCKS`; `AGENTIC_BENCH_ENFORCE_DELIVERY=0`
disables it).

## 6. Shared harness contract (QA phase A output)

```
harness/
├── HARNESS.md            # what is covered, requirement → test mapping
├── harness_lib/          # (re)copied by the helper from agentic_dev/harness_lib before every
│                         #  run — never edit it, never vendor it in specs/<name>/harness/
├── tests/                # test modules (stdlib only; use harness_lib)
├── perf/                 # perf/stress workloads
├── run_acceptance.sh     # usage: bash run_acceptance.sh <subject_dir> <out_dir>  → <out_dir>/acceptance.json
└── run_perf.sh           # usage: bash run_perf.sh <subject_dir> <out_dir>        → <out_dir>/perf.json
```

The scripts put their own directory on `PYTHONPATH` so `import harness_lib` works, and must
work from any cwd with relative or absolute arguments.

Rules: Python ≥3.11 **standard library only** (plus `harness_lib`), never
modifies the subject, never assumes a technology, finishes within the
configured timeouts, always writes its output JSON even when everything fails.
The subject has already been built (`scripts/build.sh`) when the harness runs.

`acceptance.json`:

```json
{
  "schema_version": "1.0",
  "total": 3, "passed": 1, "failed": 1, "errored": 1, "skipped": 0,
  "duration_s": 4.2,
  "tests": [
    {"id": "cli.count_basic", "requirements": ["FR-1"], "tags": ["functional"],
     "status": "passed", "duration_s": 0.1, "message": ""}
  ]
}
```

`status` ∈ `passed | failed | errored | skipped`. Tags: `functional`,
`edge_case`, `invalid_input`, `robustness`, `concurrency`, `security`.

`perf.json`:

```json
{
  "schema_version": "1.0",
  "metrics": [
    {"name": "throughput_lines_per_s", "value": 1.2e6, "unit": "lines/s",
     "better": "higher", "kind": "performance", "description": "..."},
    {"name": "peak_rss_mb", "value": 48.0, "unit": "MB",
     "better": "lower", "kind": "resource", "description": "..."}
  ],
  "notes": "..."
}
```

`kind` ∈ `performance | resource`; a metric the subject failed to produce is
reported with `"value": null` and an `"error"` string.

### 6.1 `harness_lib` API (in `agentic_dev/harness_lib/`)

```python
from harness_lib import Subject, test, run_tests, perf

subject = Subject(subject_dir)          # reads delivery.json
subject.kind                            # "cli" | "http"
r = subject.run(args, stdin=None, timeout=30, env=None)
#   → RunResult(returncode, stdout, stderr, duration_s, timed_out, peak_rss_kb)
with subject.server(timeout=60, env=None) as srv:   # picks a free port, waits for healthcheck
    resp = srv.request("POST", "/items", json={...}, headers=None, timeout=10, body=None)
    #   → HttpResult(status, headers, body: bytes, duration_s); resp.json()
    srv.base_url, srv.pid, srv.peak_rss_kb()

@test("cli.count_basic", requirements=["FR-1"], tags=["functional"], timeout=60)
def _(ctx): ...                         # ctx.subject, ctx.tmpdir; assert → failed, other exception → errored

run_tests(out_dir, modules_dir, subject_dir)          # discovers tests/*.py, writes acceptance.json
perf.time_cli(subject, args, stdin=None, repeats=3)   # → {"wall_s": median, "peak_rss_kb": max}
perf.http_load(srv, method, path, concurrency, duration_s, json=None)
#   → {"requests", "errors", "rps", "p50_ms", "p95_ms", "p99_ms"}
perf.write_perf(out_dir, metrics, notes="")           # writes perf.json
```

This is the minimum contract. The library offers more (assertion helpers
`expect_*`, `ctx.run/write/path`, `perf.run_perf_main`, `time_cli(validate=,
budget_s=)`, `HARNESS_PERF_SCALE`, `python3 -m harness_lib.runner --list` as the
authoring self-check); `agentic_dev/harness_lib/README.md` is the full
reference.

## 7. QA phase (`/bench-qa`)

`/bench-qa <run_id> model=<m>` is started separately, normally in a fresh
session and with another model (default `qa.model`). The helper step
`qa-start` records the QA model in `run.json`.

### 7.1 Phase A — plan (once per run)

Skipped when the spec ships `harness/` (the helper copies it to
`runs/<run>/qa/plan/harness/`) unless `--regenerate-harness`. Otherwise
`qa-start` seeds `work/<run>/qa/plan/` with `BRIEF.md` (rendered
`prompts/qa_plan_rules.md` + `qa_plan.md`), `SPEC.md`, `qa_notes.md` (if any),
`spec_assets/` and `harness/harness_lib/`, and the session starts
`bench-qa-planner` (preloaded `bench-qa-harness-authoring`). The planner
**never sees any implementation** (`bench_guard.py qa-plan`). It writes
`TEST_PLAN.md`, `CHANGE_REQUEST.md` (from `qa_notes.md` when it lists one) and
the full harness (§6), and self-checks it. `plan-done` copies the results to
`runs/<run>/qa/plan/` with a fresh `harness_lib`.

### 7.2 Phase B0 — deterministic harness run (per tech, no LLM)

`agentic_bench harness <run>` runs every technology **sequentially** (so
performance numbers never compete), in a fresh sandbox (§4.2), with work dir
`work/<run>/qa/<tech>/`; `harness_results/` is then copied to `runs/`:

1. Copy the delivered workspace → `subject/` and again → `probe/` (excluding
   `.git`, `.claude`, any-depth `node_modules .venv venv __pycache__ .gradle
   .pytest_cache .mypy_cache .ruff_cache`, top-level `target build dist out`;
   every `CLAUDE.md` is renamed `CLAUDE.builder.md` so builder instructions do not
   leak into QA). `probe/` gets `git init` + baseline commit.
2. Copy `qa/plan/harness/` → `harness/`.
3. In `subject/`: `bash scripts/setup.sh` as root (if declared), then
   `bash scripts/build.sh`, then `bash scripts/test.sh` — each with a timeout,
   logged to `harness_results/{setup,build,test}.log`.
4. `bash harness/run_acceptance.sh subject harness_results` and
   `bash harness/run_perf.sh subject harness_results` (skipped → empty results
   with an error note when the build failed).
5. Write `harness_results/summary.json`:

```json
{"setup": {"ran": true, "exit_code": 0, "duration_s": 1.0, "timed_out": false},
 "build": {"ran": true, "exit_code": 0, "duration_s": 30.1, "timed_out": false},
 "builder_tests": {"ran": true, "exit_code": 0, "duration_s": 5.0, "timed_out": false},
 "acceptance": {"ran": true, "exit_code": 0, "duration_s": 12.0, "timed_out": false,
                "total": 40, "passed": 35, "failed": 4, "errored": 1, "skipped": 0},
 "perf": {"ran": true, "exit_code": 0, "duration_s": 60.0, "timed_out": false, "metrics": 6}}
```

### 7.3 Phase B — evaluate (per tech, at most `qa.max_parallel` at once)

`eval-prepare <run> <tech>` adds to `work/<run>/qa/<tech>/`: `BRIEF.md`
(rendered `prompts/qa_evaluate_rules.md` + `qa_evaluate.md`, with the harness
summary), `SPEC.md`, `qa_notes.md`, `spec_assets/`, `TEST_PLAN.md`,
`CHANGE_REQUEST.md`, `build_metrics.json` (copy of `build.json`),
`rubric/RUBRIC.md`, `rubric/scorecard.schema.json`, `evidence/`. The session
starts `bench-qa-evaluator` (preloaded `bench-qa-scorecard`, `-blackbox-testing`,
`-stress-testing`, `-code-review`, `-extensibility-probe`), which may delegate
to the specialist subagents `bench-qa-*-tester/-reviewer/-prober` when its
Agent tool is available. It analyses harness failures (subject bug vs harness
bug), runs its own exploratory / invalid-input / weird-behaviour / stress
tests, reviews code and delivered tests, attempts the change request in
`probe/`, and writes `scorecard.json` (§8) + `QA_REPORT.md`. It must not modify
`subject/`. `bench_guard.py qa-tech` keeps it on its own technology.

`eval-done <run> <tech> --attempt n` copies `scorecard.json`, `QA_REPORT.md`
and `evidence/` to `runs/`, records `probe_diff.json` (`git diff HEAD` stats of
`probe/`, untracked files included) and `qa.json`, and validates the scorecard
(`scorecard.validate()`). On errors it returns a `repair_message` (rendered
`prompts/qa_repair.md`), which the session sends verbatim to the same evaluator
(SendMessage), at most `qa.repair_attempts` times.

### 7.4 Phase C — calibrate (once, if `qa.run_calibration` and ≥ 2 scorecards)

`calibrate-prepare` computes `scores.preliminary.json` and seeds
`work/<run>/qa/calibration/` with `scorecards/<tech>.json`,
`qa_reports/<tech>.md`, `harness_results/<tech>/{acceptance,perf,summary}.json`,
`scores.preliminary.json`, `SPEC.md`, `RUBRIC.md` and `BRIEF.md` (rendered
`prompts/qa_calibrate.md`). The `bench-qa-calibrator` subagent looks for
inconsistent strictness between independent evaluators and harness tests that
are broken for everyone, and writes `calibration.json`:

```json
{
  "schema_version": "1.0",
  "adjustments": [{"technology": "go", "category": "robustness", "delta": -1.0, "reason": "..."}],
  "harness_exclusions": [{"test_id": "cli.unicode_width", "reason": "test asserts behaviour SPEC.md does not require"}],
  "commentary": "Cross-technology observations (markdown)."
}
```

`calibrate-done` copies it to `runs/` and checks it; scoring clamps each
`delta` to ±`objective.calibration_max_delta` (rubric.toml) and ignores
adjustments to categories that have no QA component. `finalize` then writes
`scores.json` and the report.

## 8. Scorecard — `qa/<tech>/scorecard.json`

JSON Schema: `rubric/scorecard.schema.json`. Shape:

```json
{
  "schema_version": "1.0",
  "technology": "go",
  "summary": "2–5 sentence verdict.",
  "requirements": [
    {"id": "FR-1", "status": "pass", "evidence": "harness cli.count_basic + manual check"}
  ],
  "tests_performed": [
    {"name": "empty stdin", "kind": "invalid_input", "result": "pass", "details": "..."}
  ],
  "issues": [
    {"severity": "major", "category": "robustness", "title": "...", "details": "...", "evidence": "evidence/crash.log"}
  ],
  "harness_disputes": [{"test_id": "cli.x", "reason": "harness bug: ..."}],
  "extensibility_probe": {"attempted": true, "succeeded": true, "summary": "...", "difficulty": "easy"},
  "scores": {
    "requirements_completeness": {"score": 8.5, "confidence": "high", "justification": "...", "evidence": ["..."]}
  },
  "strengths": ["..."],
  "weaknesses": ["..."]
}
```

* `requirements[].status` ∈ `pass | partial | fail | not_implemented | untestable`;
  every requirement ID of the spec must appear exactly once.
* `tests_performed[].kind` ∈ `functional | edge_case | invalid_input | robustness |
  stress | performance | concurrency | security | fuzz | extensibility_probe | review`;
  `result` ∈ `pass | fail | warn | info`.
* `issues[].severity` ∈ `critical | major | minor | info`; `category` is a category id.
* `extensibility_probe.difficulty` ∈ `trivial | easy | moderate | hard | failed | not_attempted`.
* `scores` must contain **every category whose `source` is `qa` or `blend`**
  (§9.1) and no others; `score` is a number 0–10 (one decimal allowed);
  `confidence` ∈ `low | medium | high`; `justification` non-empty.

## 9. Scoring (`scoring.py`, run by `finalize`)

### 9.1 Categories (ids are stable; defined in `rubric/rubric.toml`)

| id | name | source | objective component |
| -- | ---- | ------ | ------------------- |
| `requirements_completeness` | Requirements completeness | blend 0.5 | weighted requirement matrix from the scorecard (MUST 3, SHOULD 2, MAY 1; pass 1, partial 0.5, fail/not_implemented 0, untestable excluded) × 10 |
| `functional_correctness` | Functional correctness | blend 0.6 | harness acceptance pass rate × 10 (calibration exclusions removed; 0 if the build failed) |
| `robustness` | Robustness & error handling | qa | — |
| `performance` | Performance & scalability | blend 0.6 | relative score of `kind=performance` perf metrics |
| `resource_efficiency` | Resource efficiency | blend 0.5 | relative score of `kind=resource` perf metrics |
| `code_quality` | Code quality & idiomatic use | qa | — |
| `architecture` | Architecture & design | qa | — |
| `extensibility` | Extensibility & maintainability | qa | — |
| `test_quality` | Delivered test quality | qa | — |
| `security` | Security & dependency hygiene | qa | — |
| `operability` | Build, docs & operability | blend 0.4 | 10 if clean build ok and delivery valid; 5 if build ok but delivery problems; 0 if build failed |
| `token_cost` | Token cost | objective | relative `totals.total_cost_usd` (falls back to weighted tokens when cost is 0/absent) |
| `agent_efficiency` | Agentic development efficiency | objective | mean of relative wall clock, relative turns and (1 − tool_error_rate) × 10; capped at `failed_build_cap` when the build did not succeed |

`blend w` means `score = w · objective + (1 − w) · qa`; if one side is missing
the other is used alone; if both are missing the category is `null` and is
excluded from the weighted overall (weights renormalised, flagged in the report).

### 9.2 Relative scores

For a metric where lower is better, the best value among the technologies of
the run scores 10 and each doubling costs `objective.points_per_doubling`
(default 2.5): `score = clamp(10 − ppd · log2(value / best), 0, 10)`; mirrored
for higher-is-better. A technology that failed to produce a metric scores 0 on
it. With a single technology, relative scores are 10 by definition (reported
as such). Several metrics of the same kind are averaged.

Weighted tokens (cost fallback): `input + output·5 + cache_creation·1.25 + cache_read·0.1`.

### 9.3 Overall scores

`overall(profile) = Σ w_c · s_c / Σ w_c` over non-null categories, for every
profile in `rubric.toml [profiles.*]`; the report leads with
`rubric.default_profile` ("agentic_fit"). Ranking = descending overall of the
default profile.

### 9.4 `scores.json`

```json
{
  "schema_version": "1.0", "run_id": "...", "calibrated": true,
  "default_profile": "agentic_fit",
  "categories": [{"id": "token_cost", "name": "Token cost", "source": "objective"}],
  "profiles": {"agentic_fit": {"token_cost": 7}},
  "technologies": {
    "go": {
      "categories": {
        "token_cost": {"score": 8.2, "objective": 8.2, "qa": null,
                       "calibration_delta": 0.0, "details": {"total_cost_usd": 3.1}}
      },
      "overall": {"agentic_fit": 7.4, "production_quality": 7.9, "cost_sensitive": 7.1},
      "rank": 1
    }
  },
  "ranking": ["go", "python"],
  "warnings": []
}
```

## 10. Commands

In Claude Code (repository root):

```
/bench-run <spec> <tech> [<tech> ...] [model=opus]
/bench-qa <run_id> [model=sonnet] [tech ...] [--regenerate-harness]
/bench-results [<run_id> ...]          # interpret and compare results (free)
/bench-new-spec, /bench-add-technology
```

Helper (from `agentic_dev/`; prints JSON; never calls a model):

```
python3 -m agentic_bench init --spec S --tech T1 T2 … [--model M] [--run-id ID]
python3 -m agentic_bench record-build <run> <tech> [--status S] [--tokens N] [--tool-uses N] [--duration-ms N] [--model M]
python3 -m agentic_bench qa-start <run> --model M [--regenerate-harness]
python3 -m agentic_bench plan-done <run>
python3 -m agentic_bench harness <run> [--tech …]
python3 -m agentic_bench eval-prepare <run> <tech>
python3 -m agentic_bench eval-done <run> <tech> [usage flags] [--attempt N]
python3 -m agentic_bench calibrate-prepare <run> | calibrate-done <run>
python3 -m agentic_bench finalize <run> | status <run> | list | doctor
global: --config PATH, --set section.key=value (repeatable)
```

## 11. Testing

`tests/` uses `unittest` only and never calls a model. `test_workflow.py` runs
the whole workflow through the helper CLI with simulated subagents (fixture
deliveries for the builders, written scorecards and calibration for QA, one
scorecard repair round) against the smoke spec in local mode. `test_hooks.py`
covers the guard's barriers and claims and the stop gate. The other modules
cover the harness library, the smoke harness, sandbox execution, scoring,
scorecards and the report.

```
cd agentic_dev && python3 -m unittest discover -s tests -v
```
