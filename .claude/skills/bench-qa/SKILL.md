---
name: bench-qa
description: QA half of the agentic_dev benchmark on a finished build run - clean rebuild and shared test suite for every build, one bench-qa-evaluator subagent per technology (adversarial tests, stress, code review, 0-10 scorecard), then a comparison report with charts. Use when the user asks to QA, grade or score the builds of a run, e.g. "/bench-qa 20261226-101500-log-analyzer model=opus".
argument-hint: <run_id> [model=opus] [effort=medium] [tech ...]
---

# /bench-qa: grade every build of a run

Arguments: `$ARGUMENTS` = `<run_id> [model=<sonnet|opus|haiku|fable>] [effort=<low|medium|high|xhigh|max>] [tech ...]`.
Without a run id, run `python3 -m agentic_bench list` and ask which one. Defaults:
`qa.model` (opus) and `qa.effort` (medium) in `agentic_dev/config.toml`.

You orchestrate; you never grade or edit anything yourself. Helper commands run
from `agentic_dev/` and print JSON; an `error` key means stop and report it.

1. **Confirm** in one line: run, technologies, QA model and effort (it costs money).
2. **Prepare** (deterministic, takes minutes; use a long Bash timeout):
   `cd agentic_dev && python3 -m agentic_bench qa-prepare <run_id> --model <model> --effort <effort> [--tech <tech>...]`
   (omit `--model` / `--effort` for the defaults; use the returned `qa_model` and `qa_effort`).
   It rebuilds every delivery from a clean copy and runs the spec's shared test
   suite and stress workload on it. Pass on any `warnings`. If a shared test turns
   out to be wrong (it rejects a reasonable reading of SPEC.md), fix it in
   `specs/<spec>/harness/`, tell the user, and rerun with `--refresh-harness` (refused
   if SPEC.md changed) so every build is measured with the same fixed suite.
   A technology with `needs_adapter: true` (the spec lets the builder design the API) gets
   step 3a before step 4.
3. **Start the evaluators.** For each technology call the Agent tool with
   `subagent_type: bench-qa-evaluator`, `model: <qa_model>`, `effort: <qa_effort>`,
   `description: qa <tech>`,
   `run_in_background: true`, and `prompt:` its `agent_prompt` **verbatim**.
   Keep `max_parallel` of them running at once (`adapter_max_parallel` for the first turn of
   `needs_adapter` technologies). **Refill a slot at once**, as under "Keep the queue moving".
3a. **Only for `needs_adapter` technologies.** Their evaluator works in two turns; the
   first ends with `ADAPTER READY` (don't record it). Wait until **all** of them have
   answered and no evaluator is running, so that nothing competes with the measurements. Then run
   `python3 -m agentic_bench qa-harness <run_id> [--tech <tech>...]` (minutes per build; use a
   long timeout or the background) and send each technology's `message` verbatim to the same
   evaluator (SendMessage), keeping `max_parallel` of them running at once. `ok: false` means its adapter is missing or broken: after its next
   `ADAPTER READY`, repeat `qa-harness` with `--tech` for it, once, then move on.
   Go to step 4 when an evaluator finishes its second turn.
4. **Record each one** when it finishes, with the exact model ID from the
   `MODEL_ID: <id>` line at the end of the evaluator's result (leave `--model-id`
   out if there is none; never fill it in yourself):
   `python3 -m agentic_bench qa-record <run_id> <tech> --tokens <total_tokens> --tool-uses <tool_uses> --duration-ms <duration_ms> --model-id <id>`
   If `ok` is false, send its `repair_message` verbatim to the same evaluator
   (SendMessage), wait, and run `qa-record` once more. Then move on either way.
**Keep the queue moving.** The moment an evaluator's result reaches you (its hand-back
message or its completion notice, whichever comes first), start or message the next one in
that same turn, before you reply to anyone. Never wait for usage numbers or for the user to
ask: run `qa-record` when the notice with the numbers arrives, and don't let that hold up
the queue.

5. **Report:** `python3 -m agentic_bench finalize <run_id>`. It writes
   `results.json`, `report.md`, `report.html` (charts) and `charts/*.svg`. Show the
   path of `report.html` and a few headline comparisons from `best_per_metric`;
   the only composite is the weighted QA score; there is no overall ranking, so don't invent one. Offer `/bench-results <run_id>`.
   If `run.json` has a `series` and all its runs are finalized, also run
   `python3 -m agentic_bench spread <series>` (free) and lead with its `report`.
