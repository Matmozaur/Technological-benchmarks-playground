---
name: bench-qa
description: QA half of the agentic_dev benchmark on a finished build run - clean rebuild and shared test suite for every build, one bench-qa-evaluator subagent per technology (adversarial tests, stress, code review, 0-10 scorecard), then a comparison report with charts. Use when the user asks to QA, grade or score the builds of a run, e.g. "/bench-qa 20261226-101500-log-analyzer model=sonnet".
argument-hint: <run_id> [model=sonnet] [tech ...]
disable-model-invocation: true
---

# /bench-qa: grade every build of a run

Arguments: `$ARGUMENTS` = `<run_id> [model=<sonnet|opus|haiku|fable>] [tech ...]`.
Without a run id, run `python3 -m agentic_bench list` and ask which one. Default
model: `qa.model` in `agentic_dev/config.toml`.

You orchestrate; you never grade or edit anything yourself. Helper commands run
from `agentic_dev/` and print JSON; an `error` key means stop and report it.

1. **Confirm** in one line: run, technologies, QA model (it costs money).
2. **Prepare** (deterministic, takes minutes; use a long Bash timeout):
   `cd agentic_dev && python3 -m agentic_bench qa-prepare <run_id> --model <model> [--tech <tech>...]`
   It rebuilds every delivery from a clean copy and runs the spec's shared test
   suite and stress workload on it. Pass on any `warnings`. If a shared test turns
   out to be wrong (it rejects a reasonable reading of SPEC.md), fix it in
   `specs/<spec>/harness/`, tell the user, and rerun with `--refresh-harness` (refused
   if SPEC.md changed) so every build is measured with the same fixed suite.
3. **Start the evaluators.** For each technology call the Agent tool with
   `subagent_type: bench-qa-evaluator`, `model: <model>`, `description: qa <tech>`,
   `run_in_background: true`, and `prompt:` its `agent_prompt` **verbatim**.
   At most `max_parallel` at once.
4. **Record each one** when it finishes:
   `python3 -m agentic_bench qa-record <run_id> <tech> --tokens <total_tokens> --tool-uses <tool_uses> --duration-ms <duration_ms>`
   If `ok` is false, send its `repair_message` verbatim to the same evaluator
   (SendMessage), wait, and run `qa-record` once more. Then move on either way.
5. **Report:** `python3 -m agentic_bench finalize <run_id>`. It writes
   `results.json`, `report.md`, `report.html` (charts) and `charts/*.svg`. Show the
   path of `report.html` and a few headline comparisons from `best_per_metric`;
   there is no overall score or ranking, so don't invent one. Offer `/bench-results <run_id>`.
