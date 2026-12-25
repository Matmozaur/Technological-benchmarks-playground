---
name: new-benchmark-suite
description: "Scaffold a new top-level benchmark suite in this repo, such as rest_api, orm, db/relational, db/time-series, db/vector, serialization or message queues. It follows the conventions of core_language, from a bundled template: README with tasks/config/run sections, CLAUDE.md, config.toml, a Dockerfile and docker-compose with resource limits from .env, a Makefile with build/bench/check/list/local targets, gitignored results/, and a hyperfine runner producing summary.json plus per-task JSON and charts. The skill also registers the suite in the root README and CLAUDE.md. Use when the user wants to start benchmarking a new category of technologies."
argument-hint: "<suite-path> [what is compared]  e.g. db/vector \"pgvector vs qdrant vs milvus\""
---

# Scaffold a new benchmark suite

Request: `$ARGUMENTS`. The first word is the suite path relative to the repo root (lowercase,
`[a-z0-9_-]` segments; nest related suites, as in `db/relational`). The rest describes what
is compared. Study `core_language/` (README.md, CLAUDE.md, Makefile, config.toml,
bench/run_benchmarks.py) as the reference implementation of the conventions.

## 1. Design first (write it into the README as you go)

- **Subjects:** the technologies compared, with pinned versions.
- **Tasks:** the workloads. Each needs deterministic, generated inputs, a size parameter, and
  an observable result that every subject must reproduce (a checksum, row count or
  response-body hash). That result is what makes `make check` meaningful and prevents
  measuring no-ops.
- **Measurement:**
  - *CLI or batch subjects* (languages, ORMs run as scripts, serializers): use the template
    runner as is (hyperfine, wall-clock).
  - *Services* (REST frameworks, databases): one compose service per subject, plus the runner
    as a client container on the same network. Replace `measure()` in the runner with a
    driver that starts the subject, waits for its health check, warms up, runs a load
    generator (`oha`/`wrk`/`k6`, pinned in the Dockerfile) at fixed concurrency and duration,
    and records `mean` (latency, in seconds) plus `p50/p95/p99`, `rps` and `errors`. Keep the
    `summary.json` shape, `{"generated", "config", "results": {task: {subject: {"mean", ...}}}}`,
    so charts and the `bench-results` MCP `list_suites` keep working. Give each subject
    identical resource limits from `.env`.
- **Fairness rules:** the same data set, schema, indexes, connection-pool size and
  durability settings (fsync, WAL), the same client, warm versus cold cache stated
  explicitly, and no subject-specific tuning unless every subject gets its equivalent.

## 2. Copy the template

```bash
python3 ${CLAUDE_SKILL_DIR}/scaffold.py <suite-path> --title "<Title>" --description "<one paragraph>"
```

This copies `${CLAUDE_SKILL_DIR}/templates/` (README.md, CLAUDE.md, config.toml, .env,
.gitignore, Dockerfile, docker-compose.yml, Makefile, bench/run_benchmarks.py, bench/plot.py,
and an example `python/` subject), fills in the placeholders, and refuses to overwrite a
non-empty directory.

## 3. Adapt it

1. Replace the example `sum` task and `python/` subject with the real tasks and subjects:
   - `bench/run_benchmarks.py`: `SUBJECTS`, `DEFAULTS["tasks"]` and `build_tasks()`.
   - `config.toml`: a `[tasks.<task>]` section per task and a `[subjects]` toggle per subject.
   - `Makefile`: `TASKS :=` list, one local build target per compiled subject (the same
     commands as the Dockerfile), and `local-build:` dependencies.
   - `Dockerfile`: pinned toolchains or clients, and compile steps into `/app/bin`.
   - `docker-compose.yml`: for services, add one service per subject with the same
     `deploy.resources` limits and health checks; the runner `depends_on` nothing (it starts
     subjects itself) or uses profiles.
2. Rewrite `README.md`: subjects table, tasks table, common interface, configuration, Docker
   and local runs, container resources, results, and notes on fairness and inherent runtime
   characteristics. Keep the section order of `core_language/README.md`.
3. Rewrite `CLAUDE.md`: the layout, the invariants specific to this suite (what must be
   identical across subjects), and the don'ts.
4. `.gitignore` must ignore `results/` and build outputs. Never commit results; the
   `protect_results` hook blocks hand edits to any `results/` directory.
5. Add a correctness gate: `--check` compares stdout across subjects. For services, compare
   response bodies or query results on a fixed probe set.

## 4. Register the suite

- Root `README.md`: add a `### <suite-path>` entry, with one line on what it compares, in the
  project-structure list (nested suites go under their group heading, e.g. `#### vector`
  under `### db`).
- Root `CLAUDE.md`: add the suite to the suite list/table with its path and how to run it.
- `bench-results` MCP: `list_suites` discovers suites automatically (a directory with
  README.md plus a Makefile or `bench/run_*.py`). Add a dedicated results tool in
  `tools/bench_mcp/server.py` only if the suite's results need special summarising.
- Optional: copy and adapt `.claude/skills/core-bench-run` into `<suite>-bench-run`, and point
  the `benchmark-fairness-reviewer` agent at the new suite's invariants.

## 5. Smoke test

```bash
cd <suite-path>
make local-check            # or: make build && make check
make local-run              # needs hyperfine locally; otherwise make bench
make list
```

Report the files created, the subjects and tasks, how to run it, and anything left as TODO
(toolchains not yet installed, subjects not yet implemented).
