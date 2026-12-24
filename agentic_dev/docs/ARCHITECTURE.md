# agentic_dev — architecture & contracts

This is the single source of truth for how the agentic-development benchmark is
wired together. Every component (orchestrator, prompts, plugins, harness library,
specs, Docker image) is written against the contracts below. If you change a
contract, update this file in the same change.

## 1. What is being measured

> *How well does technology X support **fully autonomous, one-shot** software
> development by an AI agent?*

Given **one requirements spec** and **N technologies**, the benchmark:

1. **Build** — runs one completely isolated, fully automatic Claude Code session
   per technology that implements the spec from scratch (no human in the loop,
   no access to the other builds). The builder may extend its own tooling
   (skills, subagents, MCP servers, plugins) before/while building.
2. **QA** — started separately, typically with a *different* model chosen by the
   user. It writes one technology-agnostic black-box test harness from the spec
   (never looking at any implementation), runs it deterministically against
   every build, then lets a QA agent per technology explore (invalid input,
   weird behaviour, stress), review the design and try a change request. Each QA
   agent writes a scorecard (0–10 per category, with evidence). A final
   calibration pass compares all scorecards side by side.
3. **Score & report** — deterministic aggregation of objective metrics (token
   cost, agent efficiency, harness pass-rate, performance numbers) and QA
   judgements into per-category scores, weighted overall scores (several weight
   profiles) and a Markdown report with charts.

```
 SPEC.md + techs ─► build (per tech, parallel, isolated) ─► builds/<tech>/{workspace,build.json}
                                                         │
 qa (separate cmd, other model) ─► A. plan: shared harness (spec only, no code)
                                  ├► B0. harness run per tech (deterministic, no LLM)
                                  ├► B. evaluate per tech (LLM QA lead + subagents) ─► scorecard.json
                                  └► C. calibrate (all scorecards side by side) ─► calibration.json
 score ─► scores.json      report ─► report/report.md (+ png charts)
```

## 2. Directory layout

```
agentic_dev/
├── CLAUDE.md / README.md / Makefile / config.toml
├── docs/ARCHITECTURE.md          # this file
├── agentic_bench/                # orchestrator (Python ≥3.11, stdlib only)
│   ├── __main__.py, cli.py       # `python3 -m agentic_bench ...`
│   ├── config.py                 # config.toml loading + --set overrides
│   ├── layout.py                 # every path of a run
│   ├── util.py                   # json io, templating, copying, LOC, git, logging
│   ├── spec.py                   # spec loading + requirement parsing
│   ├── technologies.py           # technology profiles
│   ├── sandbox.py                # Docker / local execution
│   ├── claude_runner.py          # headless `claude -p` invocation + stream-json parsing
│   ├── build.py                  # build phase
│   ├── harness.py                # deterministic harness execution (phase B0)
│   ├── qa.py                     # QA phases A, B, C
│   ├── scorecard.py              # scorecard validation
│   ├── scoring.py                # aggregation into scores.json
│   └── report.py                 # report.md / report.json / charts
├── prompts/
│   ├── builder/{CLAUDE.md.tmpl, prepare.md, build.md}
│   └── qa/{plan_CLAUDE.md.tmpl, plan.md, evaluate_CLAUDE.md.tmpl, evaluate.md,
│          calibrate.md, repair.md}
├── rubric/{RUBRIC.md, rubric.toml, scorecard.schema.json}
├── specs/<name>/{SPEC.md, qa_notes.md?, assets/?, harness/?}
├── technologies/<id>.toml
├── docker/{Dockerfile, README.md}
├── plugins/
│   ├── builder-toolkit/          # loaded into every builder session (--plugin-dir)
│   ├── qa-toolkit/               # loaded into every QA session; ships harness_lib/
│   └── agentic-bench/            # operator plugin for humans driving the benchmark
├── tests/                        # unittest suite (uses tests/fake_claude.py)
└── runs/                         # gitignored — one directory per run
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

All tunables (models, budgets, turns, timeouts, sandbox mode/resources,
parallelism) live in `config.toml`; any key can be overridden per invocation
with `--set section.key=value` (value parsed as TOML, falling back to string).
`config.py` returns a plain nested `dict` with defaults merged in.

## 4. Run layout — `runs/<run_id>/`

`run_id` = `YYYYmmdd-HHMMSS-<spec-name>` unless given.

```
runs/<run_id>/
├── run.json                         # run metadata (§4.1)
├── spec/                            # frozen copy of the spec dir (incl. hidden files)
├── builds/<tech>/
│   ├── workspace/                   # builder cwd (docker mode; local mode: see §4.2)
│   ├── build.json                   # §4.3
│   ├── transcript.prepare.jsonl     # raw stream-json of phase 1
│   ├── transcript.build.jsonl       # raw stream-json of phase 2
│   └── sandbox.log                  # setup/stderr/docker output
├── qa/
│   ├── plan/                        # phase A cwd: harness/, TEST_PLAN.md, CHANGE_REQUEST.md
│   │   ├── session.json             # §4.4
│   │   └── transcript.jsonl
│   ├── <tech>/                      # phase B cwd (§7.2)
│   │   ├── subject/ probe/ harness/ harness_results/ evidence/
│   │   ├── scorecard.json  QA_REPORT.md
│   │   ├── session.json  transcript.jsonl
│   └── calibration/                 # phase C cwd: calibration.json, session.json, transcript.jsonl
├── scores.preliminary.json          # scoring before calibration
├── scores.json                      # final scores (§9)
└── report/{report.md, report.json, overall.png, heatmap.png, cost.png}
```

### 4.1 `run.json`

```json
{
  "schema_version": "1.0",
  "run_id": "20261224-101500-log-analyzer",
  "created_at": "2026-12-24T10:15:00+00:00",
  "spec": {"name": "log-analyzer", "source": "/abs/path/specs/log-analyzer",
           "requirements": [{"id": "FR-1", "priority": "MUST", "text": "..."}]},
  "technologies": [{"id": "python", "label": "Python 3.12", "has_profile": true}],
  "build": {"model": "opus", "sandbox": "docker", "work_root": "/abs/...",
            "config": {"...": "snapshot of [build] + [sandbox]"},
            "status": {"python": "succeeded"}},
  "qa":    {"model": "sonnet", "sandbox": "docker", "work_root": "/abs/...",
            "status": {"plan": "succeeded", "python": "succeeded", "calibration": "succeeded"}}
}
```

Status values: `pending | running | succeeded | failed | timeout | budget_exceeded | skipped`.

### 4.2 Sandbox modes and work roots

* **docker** (default, recommended): each job (one build, one QA evaluation)
  gets its own long-lived container from `agentic-bench:latest`; the job's
  host work dir is bind-mounted at `/work` (cwd), plugins at
  `/opt/agentic-bench/plugins` (read-only). Runs as the non-root user `agent`
  (passwordless sudo) because bypass-permission mode refuses root. Work root =
  the run dir itself.
* **local**: commands run directly on the host. Because Claude Code loads every
  `CLAUDE.md` found in parent directories, agent working directories must **not**
  live inside this repository. Work root = `<paths.local_workdir_root>/<run_id>`
  (default `~/.cache/agentic-bench/work/<run_id>`), mirroring the `builds/` and
  `qa/` structure; small outputs (`scorecard.json`, `QA_REPORT.md`,
  `calibration.json`, `TEST_PLAN.md`, `harness/`, `harness_results/`) are copied
  back into the run dir after each job, and the build workspace path is recorded
  in `build.json.workspace`. Local mode requires `sandbox.local_allow_bypass = true`
  (it lets agents run arbitrary commands on the host).

`layout.py` resolves every path; nothing else may hard-code run paths.

### 4.3 `build.json`

```json
{
  "schema_version": "1.0",
  "technology": "python",
  "status": "succeeded",                 // §4.1 status values; succeeded = agent finished AND delivery valid
  "delivery_valid": true,
  "delivery_problems": [],               // hard problems (§5.1)
  "delivery_warnings": [],               // soft problems + warnings (§5.1)
  "workspace": "/abs/host/path/to/workspace",
  "model": "opus",
  "sandbox": "docker",
  "started_at": "...", "finished_at": "...",
  "phases": [ { /* PhaseMetrics, §4.4 */ } ],
  "totals": {
    "wall_clock_s": 0, "duration_api_ms": 0, "num_turns": 0, "total_cost_usd": 0,
    "input_tokens": 0, "output_tokens": 0,
    "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
    "tool_calls": 0, "tool_errors": 0, "tool_results": 0
  },
  "artifacts": {"files": 0, "loc_total": 0, "loc_by_ext": {".py": 0}, "test_files": 0},
  "extensions": {"skills_added": [], "agents_added": [], "mcp_servers": [], "plugins_enabled": []}
}
```

### 4.4 PhaseMetrics (`build.json.phases[]`, `qa/**/session.json`)

Produced by `claude_runner.run_claude()` from the stream-json transcript:

```json
{
  "name": "build", "session_id": "uuid", "model": "opus",
  "subtype": "success",                  // result.subtype or "timeout" / "no_result"
  "is_error": false, "exit_code": 0, "timed_out": false,
  "wall_clock_s": 0.0, "duration_ms": 0, "duration_api_ms": 0, "num_turns": 0,
  "total_cost_usd": 0.0,
  "usage": {"input_tokens": 0, "output_tokens": 0,
            "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0},
  "model_usage": {},                     // result.modelUsage verbatim
  "tool_calls": {"Bash": 0, "Edit": 0},  // count of tool_use blocks by tool name
  "tool_results": 0, "tool_errors": 0,   // tool_result blocks / those with is_error
  "permission_denials": 0,
  "result_text": "final assistant text (truncated to 4000 chars)"
}
```

Missing fields in the result message are tolerated (0 / null).

## 5. Build phase (`build.py`)

For each technology (parallel up to `build.max_parallel`, each fully isolated):

1. **Seed workspace**: `CLAUDE.md` (rendered `prompts/builder/CLAUDE.md.tmpl`),
   `SPEC.md`, `spec_assets/` (copy of `assets/` if any),
   `.claude/settings.json` = `{"enableAllProjectMcpServers": true}`. Never copy
   `qa_notes.md` or `harness/`. `git init` + baseline commit "seed".
2. **Sandbox**: start the job sandbox; run the profile `setup` as root.
3. **Phase 1 `prepare`** (if `build.self_tooling_phase`): `claude -p <prepare.md>`
   with `--session-id <uuid>`. The agent reads the spec, writes `PLAN.md`, and
   may add tooling to itself: project skills (`.claude/skills/*` — hot-reloaded),
   subagents (`.claude/agents/*`), MCP servers (`.mcp.json`), plugins
   (`claude plugin install … --scope project`), extra system packages (`sudo`),
   all logged in `EXTENSIONS.md`. No production code yet.
4. **Phase 2 `build`**: `claude -p <build.md> --resume <uuid>` (a new process, so
   new MCP servers / plugins from phase 1 are loaded). Implements everything,
   tests it, and produces the delivery contract (§5.1). When there is no
   phase 1, phase 2 runs with a fresh `--session-id`.
5. **Validate delivery** (§5.1), compute artifacts and extensions, commit the
   final workspace state (`git commit -am "delivery"`), write `build.json`.

Common `claude` arguments for every agent session (builder and QA):

```
claude -p <prompt> --model <model> --output-format stream-json --verbose
       --permission-mode bypassPermissions --max-turns <n> --max-budget-usd <usd>
       --plugin-dir <toolkit> --strict-mcp-config [--mcp-config <cwd>/.mcp.json]
       [--effort <level>] [--setting-sources project,local   # local mode only]
       (--session-id <uuid> | --resume <uuid>)  <claude.extra_args...>
```

`--strict-mcp-config` keeps the user's personal / claude.ai MCP servers out of
the benchmark; the workspace's own `.mcp.json` (written by the agent) is passed
explicitly when it exists at launch time. Environment passed to every session:
`AGENTIC_BENCH=1`, `AGENTIC_BENCH_ROLE=builder|qa`, `AGENTIC_BENCH_PHASE=<phase>`,
`AGENTIC_BENCH_TECH=<id>`, `AGENTIC_BENCH_ENFORCE_DELIVERY=0|1`, plus the
credential variables listed in `sandbox.pass_env` that are set on the host.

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

Validation rules live in one place, `plugins/builder-toolkit/hooks/delivery_rules.py`
(`check_workspace()`), shared by the Stop hook, the builder's `delivery-contract`
skill script and `build.py` (which falls back to a built-in subset if the module
cannot be loaded).

* **Hard problems** fail the delivery (`delivery_valid = false`, build status
  `failed`; QA still runs — a half-delivered build is still graded):
  `delivery.json` missing / invalid JSON / not an object; `kind`, `build`, `test`,
  `run` missing; `kind` not `cli|http` or different from SPEC.md's interface kind;
  a referenced script missing or outside the workspace; `kind = http` without an
  `http` object; `README.md` or `DELIVERY.md` missing.
* **Soft problems** (`soft_problems`): `README.md` / `DELIVERY.md` ≤ 200 bytes,
  `DELIVERY.md` not mentioning every requirement ID. The Stop hook enforces them,
  but the orchestrator records them in `delivery_warnings` only (QA grades them
  under `operability`).
* **Warnings**: missing optional `delivery.json` fields (`schema_version`,
  `technology`, `requirements` entries, list types), missing `EXTENSIONS.md`.

The `builder-toolkit` plugin ships a Stop hook that applies these rules and
blocks the agent from finishing while hard or soft problems remain (at most 3
times per session, `AGENTIC_BENCH_DELIVERY_MAX_BLOCKS`), when
`AGENTIC_BENCH_ENFORCE_DELIVERY=1` and `AGENTIC_BENCH_PHASE=build`.

## 6. Shared harness contract (QA phase A output)

```
harness/
├── HARNESS.md            # what is covered, requirement → test mapping
├── harness_lib/          # (re)copied by the orchestrator from plugins/qa-toolkit/harness_lib before every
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

### 6.1 `harness_lib` API (in `plugins/qa-toolkit/harness_lib/`)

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
authoring self-check); `plugins/qa-toolkit/harness_lib/README.md` is the full
reference.

## 7. QA phase (`qa.py`, `harness.py`)

`qa` is a separate command, normally run with another model
(`--model`, default `qa.model`). Sub-phases can be run individually with
`--phase plan|harness|evaluate|calibrate|all`.

### 7.1 Phase A — plan (once per run)

Skipped when the spec ships `harness/` (it is copied to `qa/plan/harness/`)
unless `--regenerate-harness`. cwd `qa/plan/` is seeded with: `CLAUDE.md`
(rendered `prompts/qa/plan_CLAUDE.md.tmpl`), `SPEC.md`, `qa_notes.md` (if any),
`spec_assets/`, `harness/harness_lib/` (copy from qa-toolkit). The QA agent
(prompt `prompts/qa/plan.md`) **never sees any implementation**. It writes
`TEST_PLAN.md`, `CHANGE_REQUEST.md` (one realistic change request for the
extensibility probe — taken from `qa_notes.md` when it lists one) and the full
harness (§6), and self-checks it (`python3 -m py_compile`, test discovery).

### 7.2 Phase B0 — deterministic harness run (per tech, no LLM)

In the tech's QA sandbox (fresh container, profile `setup` applied), with cwd
`qa/<tech>/`:

1. Copy the delivered workspace → `subject/` and again → `probe/` (excluding
   `.git`, `.claude`, any-depth `node_modules .venv venv __pycache__ .gradle
   .pytest_cache .mypy_cache .ruff_cache`, top-level `target build dist out`;
   every `CLAUDE.md` is renamed `CLAUDE.builder.md` so builder instructions do not
   leak into the QA session). `probe/` gets `git init` + baseline commit.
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

### 7.3 Phase B — evaluate (per tech, parallel up to `qa.max_parallel`)

Same sandbox/container as B0. cwd `qa/<tech>/` additionally contains:
`CLAUDE.md` (rendered `prompts/qa/evaluate_CLAUDE.md.tmpl`), `SPEC.md`,
`qa_notes.md`, `spec_assets/`, `TEST_PLAN.md`, `CHANGE_REQUEST.md`,
`build_metrics.json` (copy of `build.json`), `rubric/RUBRIC.md`,
`rubric/scorecard.schema.json`, `evidence/` (empty). The QA lead
(prompt `prompts/qa/evaluate.md`, `qa-toolkit` plugin with its subagents)
must: analyse harness failures (subject bug vs harness bug), run its own
exploratory / invalid-input / weird-behaviour / stress tests, review the code
and the delivered tests, attempt the change request in `probe/`, and write
`scorecard.json` (§8) + `QA_REPORT.md`. It must not modify `subject/`.

After the session the orchestrator validates `scorecard.json`
(`scorecard.validate()`); on errors it resumes the session with
`prompts/qa/repair.md` (`{{ERRORS}}`), at most `qa.repair_attempts` times. It
also records the probe diff (`git -C probe diff --shortstat` + list of changed
files) into `qa/<tech>/probe_diff.json`.

### 7.4 Phase C — calibrate (once, if `qa.run_calibration` and ≥ 2 scorecards)

cwd `qa/calibration/` contains `scorecards/<tech>.json`, `qa_reports/<tech>.md`,
`harness_results/<tech>/{acceptance,perf,summary}.json`,
`scores.preliminary.json`, `SPEC.md`, `RUBRIC.md`. The calibrator
(prompt `prompts/qa/calibrate.md`) looks for inconsistent strictness between
independent QA sessions and harness tests that are broken for everyone, and
writes `calibration.json`:

```json
{
  "schema_version": "1.0",
  "adjustments": [{"technology": "go", "category": "robustness", "delta": -1.0, "reason": "..."}],
  "harness_exclusions": [{"test_id": "cli.unicode_width", "reason": "test asserts behaviour SPEC.md does not require"}],
  "commentary": "Cross-technology observations (markdown)."
}
```

The orchestrator clamps each `delta` to ±`objective.calibration_max_delta`
(rubric.toml) and ignores adjustments to categories that have no QA component.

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

## 9. Scoring (`scoring.py`)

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

## 10. CLI

```
python3 -m agentic_bench run --spec specs/log-analyzer --tech python go rust \
        [--model opus] [--sandbox docker|local] [--parallel 3] [--run-id ID] [--set k=v ...]
python3 -m agentic_bench build  <run_id> [--tech ...] [--force]
python3 -m agentic_bench qa     <run_id> [--model sonnet] [--tech ...] \
        [--phase all|plan|harness|evaluate|calibrate] [--regenerate-harness] [--force]
python3 -m agentic_bench score  <run_id>
python3 -m agentic_bench report <run_id>
python3 -m agentic_bench list | status <run_id> | doctor [--sandbox docker|local]
```

Global options: `--config PATH` (default `agentic_dev/config.toml`), `--set
section.key=value` (repeatable). `run` = create run + build all; it does **not**
start QA (QA is started separately, by design). `qa --phase all` runs
plan → harness → evaluate → calibrate → score → report. Already-finished jobs are
skipped unless `--force`.

## 11. Testing

`tests/` uses `unittest` only. `tests/fake_claude.py` is a stand-in for the
`claude` binary (selected with `--set claude.bin=...`): it parses the same CLI
flags, emits realistic stream-json, and performs scripted file writes based on
`AGENTIC_BENCH_ROLE` / `AGENTIC_BENCH_PHASE` (e.g. writes a complete tiny
delivery for the smoke spec, a harness in plan, a scorecard in evaluate,
`calibration.json` in calibrate). The whole pipeline runs end-to-end in local
mode against it in seconds, at zero cost:

```
cd agentic_dev && python3 -m unittest discover -s tests -v
```
