# Repository architecture

A quick, diagram-first overview of the whole repo. Each suite has its own detailed
docs: [core_language/README.md](../core_language/README.md) and, for agentic_dev, the
contract in [agentic_dev/docs/ARCHITECTURE.md](../agentic_dev/docs/ARCHITECTURE.md).

## 1. Top-level map

```mermaid
flowchart LR
    user(["You in Claude Code"])

    subgraph claude[".claude/ - shared Claude Code layer"]
        skills["Skills<br/>core-bench-*, bench-*, new-benchmark-suite"]
        agents["Agents<br/>bench-builder, bench-qa-evaluator,<br/>benchmark-fairness-reviewer"]
        hooks["Hooks<br/>protect_results.py, bench_guard.py"]
    end

    subgraph suites["Benchmark suites"]
        core["core_language/<br/>raw compute: C, C++, Rust, Go,<br/>Java, Python, Mojo"]
        agentic["agentic_dev/<br/>one-shot agentic development<br/>per technology"]
        old["old/<br/>legacy REST API, frozen"]
    end

    subgraph docker["Docker containers"]
        coreimg["core_language image<br/>all toolchains + hyperfine"]
        agimg["agentic-bench image<br/>make shell"]
    end

    subgraph outputs["Produced outputs, gitignored"]
        coreres["core_language/results/"]
        runs["agentic_dev/runs/"]
    end

    mcp["tools/bench_mcp/server.py<br/>MCP server bench-results"]

    user --> skills
    skills --> core
    skills --> agentic
    agents --> agentic
    core --> coreimg --> coreres
    agentic --> agimg
    agentic --> runs
    hooks -. "block hand edits" .-> outputs
    mcp -- "read-only" --> coreres
    mcp -- "read-only" --> runs
    user -- "asks about results" --> mcp
```

- **Suites are independent.** Each top-level suite has its own README, CLAUDE.md,
  config, container, Makefile and runner. `old/` is kept for reference only.
- **`.claude/`** is shared: project skills (checklists and workflows), agents and
  hooks, wired in [.claude/settings.json](../.claude/settings.json).
- **Outputs are produced, never edited.** Runners write `results/` and `runs/`;
  a hook blocks hand edits.
- **[.mcp.json](../.mcp.json)** registers the stdlib-only `bench-results` MCP server,
  which reads both suites' outputs.

### Key directories

| Path | Role |
| ---- | ---- |
| [core_language/](../core_language/) | Cross-language compute benchmark (hyperfine) |
| [agentic_dev/](../agentic_dev/) | Agentic-development benchmark, run as a Claude Code workflow |
| [agentic_dev/agentic_bench/](../agentic_dev/agentic_bench/) | Deterministic helper `python3 -m agentic_bench`: measures, never calls a model |
| [agentic_dev/harness_lib/](../agentic_dev/harness_lib/) | Shared black-box test and perf library for spec harnesses |
| [agentic_dev/specs/](../agentic_dev/specs/), [agentic_dev/technologies/](../agentic_dev/technologies/) | agentic_dev inputs: specs with QA-only harnesses, technology profiles |
| [.claude/skills/](../.claude/skills/) | Project skills: workflows, checklists, subagent toolkits |
| [.claude/agents/](../.claude/agents/) | Benchmark subagents and the fairness reviewer |
| [.claude/hooks/](../.claude/hooks/) | `protect_results.py`, `bench_guard.py` |
| [website/](../website/) | Static site of the published agentic_dev runs, built from `main` and deployed to GitHub Pages by [website.yml](../.github/workflows/website.yml) |
| [tools/bench_mcp/](../tools/bench_mcp/) | `bench-results` MCP server and its tests |
| [old/](../old/) | Legacy REST API comparison, frozen |

## 2. core_language pipeline

```mermaid
flowchart LR
    cfg["config.toml<br/>sizes, threads, runs, toggles"]
    env[".env<br/>CPUS, MEMORY, GPU_COUNT"]
    img["Dockerfile + docker-compose<br/>make build"]
    impl["One implementation per language<br/>c, cpp, rust, go, java, python, mojo"]
    runner["bench/run_benchmarks.py<br/>hyperfine per task and language"]
    res["results/<br/>summary.json + raw task JSON"]
    plot["bench/plot.py<br/>bar chart per task"]
    verify["bench/verify_checksums.py<br/>all languages must agree"]
    mcp["MCP core_language_results"]

    env --> img
    impl --> img
    img -- "make bench / make TASK" --> runner
    cfg -- "mounted read-only" --> runner
    runner --> res
    res --> plot
    res --> mcp
    impl --> verify
```

- **Same CLI, same algorithm, same checksum** in every language:
  `<program> <task> <n> [m]`. The printed checksum prevents dead-code elimination and
  proves equivalence; `verify_checksums.py` checks it at tiny sizes.
- **`.env`** sets the container limits; **`config.toml`** is mounted, so tuning it
  needs no rebuild.
- **Results** land in `core_language/results/` (`summary.json`, per-task JSON, charts).
  Local runs without Docker are for development (`make local-build`, `make local-run`).

## 3. agentic_dev workflow

```mermaid
sequenceDiagram
    actor U as You
    participant S as Claude Code session
    participant H as Helper agentic_bench
    participant B as bench-builder x N
    participant Q as bench-qa-evaluator x N

    U->>S: /bench-run SPEC TECHS
    S->>H: init
    H-->>S: workspaces in work/RUN/builds/TECH and one agent_prompt each
    par one builder per technology
        S->>B: agent_prompt, verbatim
        B->>B: build alone, one shot, guarded by bench_guard.py
        B-->>S: done, with usage
    end
    S->>H: record-build per technology
    H-->>H: check delivery, commit, store usage and model in runs/RUN

    U->>S: /bench-qa RUN
    S->>H: qa-prepare
    H-->>H: clean rebuild, own tests, shared acceptance suite and stress workload
    par one evaluator per technology
        S->>Q: agent_prompt, verbatim
        Q->>Q: triage, attack, review, write scorecard.json
        Q-->>S: done, with usage
    end
    S->>H: qa-record per technology
    S->>H: finalize
    H-->>U: results.json, report.md, report.html, charts in runs/RUN
```

- **Two flows, two subagents.** `/bench-run` builds the same spec once per technology
  in parallel; `/bench-qa` grades every build, usually on a different model. Skills:
  [bench-run](../.claude/skills/bench-run/), [bench-qa](../.claude/skills/bench-qa/);
  [bench-full](../.claude/skills/bench-full/) chains both and explains the report.
- **The session only orchestrates**: it passes each `agent_prompt` verbatim and records
  usage as reported. It never builds, fixes or grades.
- **Builders** get only `SPEC.md` and a brief, plus preloaded toolkits
  (`bench-builder-delivery`, `bench-builder-self-extend`), and must leave a delivery:
  `README.md` and `scripts/build.sh`, `test.sh`, `run.sh`.
- **The helper measures.** `qa-prepare` rebuilds each delivery from a clean copy and runs
  the spec's shared harness (built on `harness_lib`), one technology at a time so perf
  numbers don't compete.
- **Evaluators** (toolkits `bench-qa-testing`, `bench-qa-scorecard`) score four criteria
  from evidence and list issues by severity.
- **Models are recorded.** Builder default is sonnet, QA default is opus, both with a
  configurable effort level (default medium); exact model IDs go into the run, see
  [agentic_dev/config.toml](../agentic_dev/config.toml).
- **The report** puts every metric side by side (acceptance, clean rebuild, QA scores
  and issues, builder cost, tokens, tool calls and time, stress performance), adds a weighted
  QA score, score and correctness against cost and against time charts, and the task
  description.

## 4. Guardrails

```mermaid
flowchart TB
    edit["Any Edit or Write tool call"]
    pr{"protect_results.py<br/>target in results/ or agentic_dev/runs/?"}
    deny1["Denied: re-run the runner instead"]
    ok1["Allowed"]
    edit --> pr
    pr -- "yes" --> deny1
    pr -- "no" --> ok1

    sub["Tool call by a bench-* subagent"]
    bg{"bench_guard.py role"}
    bld["builder: only its own<br/>work/RUN/builds/TECH"]
    qa["qa: only its own<br/>work/RUN/qa/TECH"]
    both["Never: specs harness, rubric anchors,<br/>other technologies, runs/"]
    sub --> bg
    bg --> bld
    bg --> qa
    bld --> both
    qa --> both

    fr["benchmark-fairness-reviewer agent<br/>read-only review"]
    chk["Algorithmic equivalence, flag parity,<br/>measurement bias, dead-code risk"]
    fr --> chk
```

- **[protect_results.py](../.claude/hooks/protect_results.py)** is project-wide
  (PreToolUse on Edit, Write, NotebookEdit): outputs come from runners only.
- **[bench_guard.py](../.claude/hooks/bench_guard.py)** runs only for the two benchmark
  subagents (declared in their frontmatter). The first run path an agent touches
  claims its run and technology, so parallel agents can't peek at each other. It is a
  best-effort barrier, not a security boundary.
- **[benchmark-fairness-reviewer](../.claude/agents/benchmark-fairness-reviewer.md)**
  is a read-only second opinion after changing a language, task or build flag.
- **Cost guard:** `/bench-run`, `/bench-qa` and `/bench-full` spend real money and run only on request;
  `make test` in `agentic_dev/` simulates the subagents for free.

## 5. Reading results

```mermaid
flowchart LR
    q(["Question about results"])
    skill["bench-results skill<br/>interpret and compare runs"]
    mcp["MCP server bench-results"]
    t1["list_suites"]
    t2["core_language_results"]
    t3["agentic_list_runs<br/>agentic_run_status"]
    t4["agentic_results<br/>agentic_scorecard"]
    t5["agentic_compare_runs<br/>agentic_rubric"]
    files["results/summary.json<br/>runs/RUN/results.json, scorecards"]

    q --> skill
    q --> mcp
    skill --> mcp
    mcp --> t1
    mcp --> t2
    mcp --> t3
    mcp --> t4
    mcp --> t5
    t2 --> files
    t3 --> files
    t4 --> files
    t5 --> files
    skill -. "fallback: reads files" .-> files
```

- **[tools/bench_mcp/](../tools/bench_mcp/)**: zero-dependency stdio server, read-only,
  pre-approved in `.claude/settings.json`. Tools appear as
  `mcp__bench-results__<tool>`.
- **[bench-results skill](../.claude/skills/bench-results/SKILL.md)** explains the
  metrics side by side, the QA score against cost and time and QA findings, using the MCP server
  when available.
- **Offline**: open `agentic_dev/runs/RUN/report.html`, or run
  `python3 -m agentic_bench finalize RUN` to regenerate a report for free.
