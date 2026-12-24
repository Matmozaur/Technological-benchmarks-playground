---
name: run-benchmark
description: Start an agentic_bench build run - choose a spec, the technologies to compare and the builder model, check the environment with doctor, set sandbox mode and budgets, launch `python3 -m agentic_bench run` in the background and report progress with `status`. Never starts QA. Use when the user asks to benchmark or compare technologies or languages on a spec, start or resume builds, or rebuild one technology.
argument-hint: "[spec] [tech ...] [--model M]"
---

# Run the build phase

This **costs real money**. Each technology gets one fully autonomous Claude
Code session, or two if the prepare phase is on. Confirm the spec, the
technologies, the builder model, the sandbox and the budget caps with the
user before launching, even if they invoked this skill. Run every command
from `agentic_dev/`.

Request: `$ARGUMENTS`

## 1. Preflight (free)

```bash
cd agentic_dev
python3 -m agentic_bench doctor               # add --sandbox local to check local mode
ls specs/ technologies/                       # available specs / technology profiles
python3 -m agentic_bench list                 # existing runs
```

- `doctor` prints `OK` or `ERR` for Docker, the `agentic-bench:latest`
  image, the `claude` CLI, credentials and each toolchain. If the image is
  missing, run `make image` once (it takes several minutes). Fix credentials
  on the host: the variables in `sandbox.pass_env` (for example
  `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN`) are forwarded into the
  sandboxes.
- For a new or changed spec, lint it first:
  `python3 "${CLAUDE_SKILL_DIR}/../new-spec/scripts/lint_spec.py" specs/<name>`,
  or use `/agentic-bench:new-spec`.
- Technologies: any profile id in `technologies/` (`python`, `go`, `rust`,
  `typescript`, ...) or any other string, which gets generic hints and no
  setup (`--tech zig`). Use `/agentic-bench:add-technology` for a proper
  profile.

## 2. Choose parameters

| Choice | Flag / override | Default (`config.toml`) |
| ------ | --------------- | ----------------------- |
| builder model | `--model opus\|sonnet\|haiku\|<full id>` | `build.model = "opus"` |
| reasoning effort | `--set build.effort="high"` | CLI default |
| concurrency | `--parallel N` | `build.max_parallel = 3` |
| sandbox | `--sandbox docker\|local` | `docker` |
| prepare phase (plan and self-extend) | `--set build.self_tooling_phase=false` to skip | on |
| Stop hook (delivery contract) | `--set build.enforce_delivery_hook=false` | on |
| budget per phase | `--set build.prepare.max_budget_usd=3 --set build.build.max_budget_usd=25` | 3 / 25 USD |
| turns / timeout | `--set build.build.max_turns=300 --set build.build.timeout_minutes=150` | 300 / 150 min |
| run id | `--run-id my-id` | `YYYYmmdd-HHMMSS-<spec>` |

**Worst-case build cost** = number of technologies × (`prepare.max_budget_usd`
+ `build.max_budget_usd`), which is about **$28 per technology** by default.
Real spend is usually well below the cap. A smoke run with `haiku` on
`smoke-wordfreq` costs a few dollars in total. State the cap to the user.
QA is extra and started separately: plan ≤ $8, plus evaluate ≤ $15 per
technology, plus calibrate ≤ $4.

For fair comparisons, keep the model, the budgets and the config identical
across the technologies of a run. Compare models with separate runs on the
same spec.

### Sandbox modes

- **docker** (recommended): one isolated container per job from
  `agentic-bench:latest`, running as the non-root user `agent` with
  passwordless sudo. Network comes from `sandbox.network` (`bridge`).
  Resources come from `sandbox.cpus` and `sandbox.memory`.
- **local**: the agents run **directly on this machine** with permissions
  bypassed. It is refused unless explicitly enabled:
  `--sandbox local --set sandbox.local_allow_bypass=true`. Work directories
  live under `~/.cache/agentic-bench/work/<run_id>`, outside the repo. Only
  suggest it on a disposable machine or VM, and say so plainly.

## 3. Launch (long-running: use the Bash tool with `run_in_background: true`)

```bash
cd agentic_dev
python3 -m agentic_bench run --spec specs/<name> --tech python go rust --model opus \
    [--parallel 3] [--run-id ID] [--set build.build.max_budget_usd=10 ...]
```

The equivalent Make target is
`make run SPEC=<name> TECH="python go rust" MODEL=opus SET="build.build.max_budget_usd=10"`.
The first log line names the run (`run <run_id> created at runs/<run_id>`).

## 4. Monitor (free)

```bash
python3 -m agentic_bench status <run_id>     # per-tech status, cost, turns, wall clock
```

- Report progress when the user asks, or on completion. Do not poll in a
  tight loop. Builds take from minutes up to `timeout_minutes`.
- Per-tech details are in `runs/<run_id>/builds/<tech>/`: `build.json`,
  `sandbox.log`, and `transcript.prepare.jsonl` / `transcript.build.jsonl`
  (stream-json).
- Status values: `pending | running | succeeded | failed | timeout | budget_exceeded | skipped`.
  `succeeded` means the agent finished **and** the delivery contract is
  valid. A `failed` build with `delivery_problems` is still graded by QA.
- To stop a run, stop the background task. Then check for leftover
  containers (`docker ps --filter ancestor=agentic-bench:latest`) and remove
  them with `docker rm -f <id>`.

## 5. When the builds finish

Summarise each technology: its status, `delivery_valid` and
`delivery_problems`, `totals.total_cost_usd`, turns, wall clock, and
self-added extensions, all from `build.json`. Then **stop**. Do not start QA
automatically. Suggest it instead, with a model different from the builder:

```bash
python3 -m agentic_bench qa <run_id> --model sonnet        # see /agentic-bench:run-qa
```

## Re-running builds

```bash
python3 -m agentic_bench build <run_id> --tech go --force   # rebuild one technology (same run, same spec)
python3 -m agentic_bench build <run_id>                     # finish technologies that never completed
```

A rebuild replaces that technology's build. Rerun its QA afterwards with
`qa <run_id> --tech go --force`, then recalibrate.

Never edit anything under `runs/` by hand. A project hook blocks it. Re-run
the phase instead.
