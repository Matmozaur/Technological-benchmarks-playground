---
name: run-qa
description: Start or redo the agentic_bench QA phase on a finished build run with a user-chosen QA model - shared black-box harness (plan), deterministic harness runs, per-technology QA evaluation with adversarial/stress testing and 0-10 scorecards, cross-technology calibration, then scoring and the report. Covers phases, costs, and re-running single technologies or phases with --force. Use when builds are done and the user wants them tested, graded or re-graded.
argument-hint: "<run_id> [--model M] [--phase all|plan|harness|evaluate|calibrate] [--tech ...]"
---

# Run the QA phase

QA is a **separate command**. By design it never starts automatically
after the builds. It costs money, so confirm the run, the QA model, the
phases and the budget caps with the user first. Run every command from
`agentic_dev/`.

Request: `$ARGUMENTS`

## 1. Preconditions (free)

```bash
cd agentic_dev
python3 -m agentic_bench list
python3 -m agentic_bench status <run_id>      # every tech to grade needs a build.json
```

Failed builds are still graded, because a half delivery is still a result.
Technologies without a `build.json` are skipped with an error.

## 2. Pick the QA model

- **Recommend a different model from the builder** (`run.json` →
  `build.model`). That reduces self-preference bias, and the orchestrator
  logs a note when they match. For example: builder `opus` → QA `sonnet`,
  or builder `sonnet` → QA `opus`.
- Use the **same QA model** for every run you intend to compare.
- Flag: `--model <alias|full id>`. The default is `qa.model` (`sonnet`).
  Effort: `--set qa.effort="high"`.

## 3. Phases and cost

| Phase | What happens | LLM? | Budget cap (default) |
| ----- | ------------ | ---- | -------------------- |
| `plan` (A) | Writes `TEST_PLAN.md`, `CHANGE_REQUEST.md` and one technology-agnostic harness from SPEC.md and qa_notes.md. Never sees code. **Skipped when the spec ships `harness/`** | yes, once | `qa.plan.max_budget_usd = 8` |
| `harness` (B0) | Per tech: clean setup/build/test of the delivery, then the shared acceptance and perf harness | **no**, free apart from compute | n/a |
| `evaluate` (B) | B0, then a QA lead per tech that triages harness failures, runs exploratory, invalid-input, weird-behaviour and stress tests, reviews design, code and tests, attempts the change request in `probe/`, and writes `scorecard.json` + `QA_REPORT.md`. Invalid scorecards get up to `qa.repair_attempts` repairs | yes, per tech | `qa.evaluate.max_budget_usd = 15` |
| `calibrate` (C) | Compares all scorecards side by side, adjusts inconsistent strictness (±2 max) and excludes harness tests that are broken for everyone. Then **score + report** | yes, once (needs 2 or more scorecards) | `qa.calibrate.max_budget_usd = 4` |
| `all` | plan → harness → evaluate → calibrate → score → report | | |

**Worst case** = 8 + 15 × number of technologies + 4 USD. Lower it with, for
example, `--set qa.evaluate.max_budget_usd=8 --set qa.evaluate.max_turns=150`.
Other knobs: `--parallel N` (`qa.max_parallel`),
`--set qa.run_calibration=false`, and `--sandbox docker|local` (local needs
`--set sandbox.local_allow_bypass=true`).

## 4. Launch (long-running: Bash with `run_in_background: true`)

```bash
cd agentic_dev
python3 -m agentic_bench qa <run_id> --model sonnet                 # everything
```

The Make equivalent is `make qa RUN=<run_id> QA_MODEL=sonnet [PHASE=evaluate] [TECHS="go"]`.

A cautious step-by-step variant inspects the cheap results before paying for
evaluation:

```bash
python3 -m agentic_bench qa <run_id> --model sonnet --phase plan      # then read qa/plan/TEST_PLAN.md, harness/HARNESS.md, CHANGE_REQUEST.md
python3 -m agentic_bench qa <run_id> --phase harness                  # free: acceptance + perf numbers per tech
python3 -m agentic_bench qa <run_id> --model sonnet --phase evaluate
python3 -m agentic_bench qa <run_id> --model sonnet --phase calibrate # also scores + writes the report
```

Monitor with `python3 -m agentic_bench status <run_id>` (the `[qa]` section).
Per-tech files are in `runs/<run_id>/qa/<tech>/`: `harness_results/summary.json`,
`acceptance.json`, `perf.json`, `scorecard.json`, `QA_REPORT.md`,
`probe_diff.json`, `transcript.jsonl` and `session.json`.

## 5. Re-running

Finished steps are skipped unless `--force`:

- plan is done when `qa/plan/harness/run_acceptance.sh` exists
- a tech is done when it has a valid `scorecard.json` (for `--phase harness`,
  when `summary.json` exists)
- calibration is done when `calibration.json` exists

```bash
python3 -m agentic_bench qa <run_id> --model sonnet --phase evaluate --tech go --force   # regrade one tech
python3 -m agentic_bench qa <run_id> --model sonnet --phase calibrate --force            # then recalibrate + rescore
python3 -m agentic_bench qa <run_id> --model sonnet --phase plan --force --regenerate-harness   # new harness, even if the spec ships one
python3 -m agentic_bench score <run_id> && python3 -m agentic_bench report <run_id>      # free re-score after rubric changes
```

After a new harness, rerun `--phase evaluate --force` for **every**
technology. Otherwise the techs are graded against different tests.

## 6. Finish

Summarise each technology: the acceptance pass rate, the critical and major
issues, and the overall score under the default profile, with the report
path (`runs/<run_id>/report/report.md`). Then offer `/agentic-bench:analyze-results`
for a deeper comparison. Never hand-edit `runs/`; a hook blocks it. Never
show a QA agent the builders' code during plan, because the information
barriers are part of the benchmark.
