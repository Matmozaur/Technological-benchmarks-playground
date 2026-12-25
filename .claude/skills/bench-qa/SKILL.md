---
name: bench-qa
description: Run the QA half of the agentic_dev benchmark on a finished build run from this Claude Code session - phase A shared black-box harness (bench-qa-planner), phase B0 deterministic clean rebuild + harness per technology, phase B one bench-qa-evaluator per technology (adversarial, stress, review, extensibility probe, 0-10 scorecard), phase C calibration, then scores and report. Use when the user asks to QA, test, grade or score the builds of a run, e.g. "/bench-qa 20261225-101500-log-analyzer model=sonnet".
argument-hint: <run_id> [model=sonnet] [tech ...] [--regenerate-harness]
disable-model-invocation: true
---

# /bench-qa: grade every build of a run

Arguments: `$ARGUMENTS`, read as `<run_id> [model=<sonnet|opus|haiku|fable>]
[tech ...] [--regenerate-harness]`. Without a run id, list the runs
(`python3 -m agentic_bench list`) and ask which one. The default model is
`qa.model` in `agentic_dev/config.toml`. A QA model that differs from the
builder model reduces self-preference bias: say so if they are the same.

You are the **orchestrator**. You don't grade anything yourself; the
subagents do, and the helper measures. Give every technology the same
treatment, pass prompts verbatim, and never edit builds, scorecards or
results. All helper commands run from `agentic_dev/` and print JSON.

## 0. Confirm (this costs real money)

State in one line: run, technologies, QA model. If the user didn't give the
model and the run's builder model is the default QA model, ask once.

## 1. Phase A: the shared harness

```bash
cd agentic_dev && python3 -m agentic_bench qa-start <run_id> --model <model> [--regenerate-harness]
```

- `needed: false`: the spec ships its harness. Go on.
- `needed: true`: call the Agent tool with `subagent_type: bench-qa-planner`,
  `model: <model>`, `description: qa plan`, `prompt:` the `agent_prompt`
  verbatim. Wait for it (foreground is fine), then run
  `python3 -m agentic_bench plan-done <run_id>`. If `ok` is false, send the
  planner the `problems` once (SendMessage to the same agent) and re-check;
  if it still fails, stop and report.

## 2. Phase B0: clean rebuild and shared harness (deterministic)

```bash
cd agentic_dev && python3 -m agentic_bench harness <run_id> [--tech ...]
```

This runs sequentially and may take a while: use a long Bash timeout (up to
10 minutes) or run it in the background and wait for it. Show the per-technology
line (clean build, acceptance passed/total).

## 3. Phase B: one evaluator per technology

For each technology: `python3 -m agentic_bench eval-prepare <run_id> <tech>`,
then the Agent tool with `subagent_type: bench-qa-evaluator`, `model: <model>`,
`description: qa <tech>`, `prompt:` the `agent_prompt` verbatim,
`run_in_background: true`. Run at most `qa.max_parallel` (default 3) at once;
evaluators run stress tests, so fewer at a time gives cleaner numbers.

When an evaluator finishes, record it with its usage from the completion notice:

```bash
cd agentic_dev && python3 -m agentic_bench eval-done <run_id> <tech> --status completed \
  --tokens <total_tokens> --tool-uses <tool_uses> --duration-ms <duration_ms> --model <model> --attempt 0
```

If the result has `repair_message`, send it **verbatim** to the same evaluator
with SendMessage, wait, and run `eval-done` again with `--attempt 1` (then 2).
Stop repairing when `status` is `succeeded` or `failed`.

## 4. Phase C: calibration

`python3 -m agentic_bench calibrate-prepare <run_id>`. If `needed` is true,
start `bench-qa-calibrator` with the `agent_prompt` verbatim (`model: <model>`,
foreground), then `python3 -m agentic_bench calibrate-done <run_id>`.

## 5. Scores and report

```bash
cd agentic_dev && python3 -m agentic_bench finalize <run_id>
```

Show the ranking with the default-profile overall scores and the report path
(`agentic_dev/runs/<run_id>/report/report.md`). Then offer `/bench-results <run_id>`
for the per-category breakdown and the other weight profiles.
