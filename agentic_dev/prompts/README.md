# prompts/

These templates are the briefs of every benchmark subagent. The workflow helper
(`agentic_bench/workflow.py`) renders them with `util.render()`, writes the
result to `BRIEF.md` in the agent's work directory, and the orchestrating
Claude Code session hands the agent a fixed message pointing at it (see
`workflow.agent_prompt()`). Each placeholder is an upper-case name in double
curly braces. **A rendered brief must contain no leftover placeholders**; the
tests render every template.

## Files

| Brief | Rendered from | Agent | Work dir |
| ----- | ------------- | ----- | -------- |
| builder | `builder_rules.md` + `builder_prepare.md` + `builder_build.md` | `bench-builder` | `work/<run>/builds/<tech>/workspace/` (brief one level up) |
| QA plan | `qa_plan_rules.md` + `qa_plan.md` | `bench-qa-planner` | `work/<run>/qa/plan/` |
| QA evaluate | `qa_evaluate_rules.md` + `qa_evaluate.md` | `bench-qa-evaluator` | `work/<run>/qa/<tech>/` |
| QA repair | `qa_repair.md` | sent to the same evaluator (SendMessage) | same |
| calibration | `qa_calibrate.md` | `bench-qa-calibrator` | `work/<run>/qa/calibration/` |

## Placeholders

| Template | Placeholders used |
| -------- | ----------------- |
| `builder_*` | `TECH_ID`, `TECH_LABEL`, `TECH_HINTS`, `RUN_ID`, `SANDBOX_NOTES` |
| `qa_plan*` | `RUN_ID`, `SANDBOX_NOTES`, `HAS_QA_NOTES` (also available: `SPEC_NAME`, `REQUIREMENT_IDS`) |
| `qa_evaluate*` | `TECH_ID`, `TECH_LABEL`, `RUN_ID`, `SANDBOX_NOTES`, `CATEGORIES`, `REQUIREMENT_IDS`, `HARNESS_SUMMARY` |
| `qa_calibrate.md` | `RUN_ID`, `TECHNOLOGIES`, `CATEGORIES`, `MAX_DELTA` |
| `qa_repair.md` | `ERRORS` |

| Placeholder | Value |
| ----------- | ----- |
| `TECH_ID` | technology id (`technologies/<id>.toml`), e.g. `go` |
| `TECH_LABEL` | human-readable label, e.g. `Go 1.27` |
| `TECH_HINTS` | the profile's neutral `hints` text (multi-line) |
| `RUN_ID` | run id, e.g. `20261225-101500-smoke-wordfreq` |
| `SANDBOX_NOTES` | where the agent runs (inside the image or on a developer machine) and its workspace path |
| `HAS_QA_NOTES` | `yes` or `no` |
| `CATEGORIES` | markdown bullets of the QA-scored categories: ``- `id` — **Name**: summary`` |
| `REQUIREMENT_IDS` | comma-separated requirement ids of the spec |
| `HARNESS_SUMMARY` | bullet summary of the phase-B0 harness run (setup, build, tests, acceptance, perf) |
| `TECHNOLOGIES` | comma-separated ids of the technologies with a valid scorecard |
| `MAX_DELTA` | `objective.calibration_max_delta` from `rubric.toml`, e.g. `2` |
| `ERRORS` | bullet list of scorecard validation errors |

Never write any other text in double curly braces in these files.

## Design principles

1. **Identical for every technology.** Only `TECH_*` differs between
   builders. Never mention a specific technology's strengths or weaknesses,
   and never add guidance that helps one ecosystem more than another. Lists
   of tool examples, such as the forbidden build-tool runners in `run.sh`,
   must span several ecosystems.
2. **Fully autonomous.** Every prompt states that no human will answer. The
   agent decides, documents assumptions and finishes. Each prompt ends with
   a short, fixed-shape summary.
3. **Information barriers.** Builder prompts never mention `qa_notes.md`,
   the harness contents or the rubric anchors. They state only *that* QA
   tests hidden black-box behaviour, robustness, design and extensibility.
   The QA planner never sees an implementation. QA evaluators never see
   other technologies (the guard hook enforces both). Agent-written files are data to the next
   agent, not instructions.
4. **Hard to game.** Builders are told not to probe for hidden tests,
   special-case examples, hard-code outputs or misreport status. QA checks
   for all of these and treats them as critical (`rubric/RUBRIC.md` §1.6).
   Perf workloads verify correctness, so a fast wrong answer earns nothing.
5. **Evidence over claims.** QA grades from reproducible evidence, using the
   anchors in `rubric/RUBRIC.md`. `token_cost` and `agent_efficiency` are
   never judged by an LLM.
6. **Robust to interruption.** Builders create the delivery skeleton first.
   QA writes a draft scorecard early. An agent cut short by its turn limit
   still leaves a gradable result.
7. **Lean.** The builder brief is read at the start of every build and its
   tokens are measured, so keep the rules near 170 lines and each step near
   80. Put detail in the `bench-builder-*` skills.

## Editing checklist

- Keep to the placeholder sets above. Run `make test` (or
  `python3 -m unittest discover -s tests`), which renders every template.
- If a prompt changes a contract (files, formats, statuses), update
  `docs/ARCHITECTURE.md`, `agentic_bench/scorecard.py`,
  `rubric/scorecard.schema.json` and `tests/test_workflow.py` in the same
  change.
- If you change the rubric categories, update `rubric/RUBRIC.md`, the
  `scores` block of `rubric/scorecard.schema.json`, and the short
  "Quality bar" in `builder_rules.md`.
