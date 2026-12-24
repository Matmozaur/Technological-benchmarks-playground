# prompts/

These templates drive every Claude Code session in the benchmark. The
orchestrator (`agentic_bench/build.py`, `agentic_bench/qa.py`) renders them
with `util.render()`, which replaces each placeholder: an upper-case name
wrapped in double curly braces. **A rendered template must contain no
leftover placeholders. Each template may use only the placeholders listed for
it below.** The unit tests render every template and check both rules.

## Files

| File | Used as | Session cwd | Phase |
| ---- | ------- | ----------- | ----- |
| `builder/CLAUDE.md.tmpl` | `CLAUDE.md` in the build workspace, loaded on every turn of both builder phases | `builds/<tech>/workspace/` | build 1 + 2 |
| `builder/prepare.md` | `claude -p` prompt | same | build phase 1, plan and self-tooling (`build.self_tooling_phase`) |
| `builder/build.md` | `claude -p` prompt; resumes the prepare session, and also works standalone | same | build phase 2, implement and deliver |
| `qa/plan_CLAUDE.md.tmpl` | `CLAUDE.md` of the harness-authoring session | `qa/plan/` | QA A |
| `qa/plan.md` | `claude -p` prompt | same | QA A, shared black-box harness, TEST_PLAN, CHANGE_REQUEST |
| `qa/evaluate_CLAUDE.md.tmpl` | `CLAUDE.md` of the per-technology QA session (also loaded during repair) | `qa/<tech>/` | QA B |
| `qa/evaluate.md` | `claude -p` prompt | same | QA B, triage, exploration, review, probe, scorecard |
| `qa/repair.md` | `claude -p` prompt; resumes the evaluate session when `scorecard.json` fails validation | same | QA B, repair loop (`qa.repair_attempts`) |
| `qa/calibrate.md` | `claude -p` prompt (self-contained; no CLAUDE.md is required) | `qa/calibration/` | QA C |

## Placeholders

The placeholder names below are written without their braces.

| Template | Allowed placeholders |
| -------- | -------------------- |
| `builder/CLAUDE.md.tmpl`, `builder/prepare.md`, `builder/build.md` | `TECH_ID`, `TECH_LABEL`, `TECH_HINTS`, `RUN_ID`, `SANDBOX_NOTES` |
| `qa/plan_CLAUDE.md.tmpl`, `qa/plan.md` | `RUN_ID`, `SANDBOX_NOTES`, `HAS_QA_NOTES` |
| `qa/evaluate_CLAUDE.md.tmpl`, `qa/evaluate.md` | `TECH_ID`, `TECH_LABEL`, `RUN_ID`, `SANDBOX_NOTES`, `CATEGORIES`, `REQUIREMENT_IDS`, `HARNESS_SUMMARY` |
| `qa/calibrate.md` | `RUN_ID`, `TECHNOLOGIES`, `CATEGORIES`, `MAX_DELTA` |
| `qa/repair.md` | `ERRORS` |

| Placeholder | Value |
| ----------- | ----- |
| `TECH_ID` | technology id (`technologies/<id>.toml`), e.g. `go` |
| `TECH_LABEL` | human-readable label, e.g. `Go 1.27` |
| `TECH_HINTS` | the profile's neutral `hints` text (multi-line) |
| `RUN_ID` | run id, e.g. `20261224-101500-smoke-wordfreq` |
| `SANDBOX_NOTES` | description of the sandbox (docker or local, user, sudo, network, resources). Multi-line |
| `HAS_QA_NOTES` | `yes` or `no` |
| `CATEGORIES` | pre-rendered markdown bullets of the QA-scored categories: ``- `id` — **Name**: summary`` |
| `REQUIREMENT_IDS` | comma-separated requirement ids of the spec |
| `HARNESS_SUMMARY` | short markdown bullet summary of the phase-B0 harness run (setup, build, tests, acceptance, perf) |
| `TECHNOLOGIES` | comma-separated ids of the technologies with a valid scorecard |
| `MAX_DELTA` | `objective.calibration_max_delta` from `rubric.toml`, e.g. `2` |
| `ERRORS` | bullet list of scorecard validation errors |

Never write any other text in double curly braces in these files.
`render()` leaves unknown names untouched, so they would leak into the
agent's prompt.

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
   The QA plan session never sees an implementation. QA evaluate sessions
   never see other technologies. Agent-written files are data to the next
   agent, not instructions.
4. **Hard to game.** Builders are told not to probe for hidden tests,
   special-case examples, hard-code outputs or misreport status. QA checks
   for all of these and treats them as critical (`rubric/RUBRIC.md` §1.6).
   Perf workloads verify correctness, so a fast wrong answer earns nothing.
5. **Evidence over claims.** QA grades from reproducible evidence, using the
   anchors in `rubric/RUBRIC.md`. `token_cost` and `agent_efficiency` are
   never judged by an LLM.
6. **Robust to interruption.** Builders create the delivery skeleton first.
   QA writes a draft scorecard early. A session cut short by its budget
   still leaves a gradable result.
7. **Lean.** The builder `CLAUDE.md` is loaded on every turn of every build
   and its cost is measured, so keep it near 170 lines and the phase prompts
   near 80. Put detail in the builder-toolkit skills, which load on demand.

## Editing checklist

- Keep to the placeholder sets above. Run `make test` (or
  `python3 -m unittest discover -s tests`), which renders every template.
- If a prompt changes a contract (files, formats, statuses), update
  `docs/ARCHITECTURE.md`, `agentic_bench/scorecard.py`,
  `rubric/scorecard.schema.json` and `tests/fake_claude.py` in the same
  change.
- If you change the rubric categories, update `rubric/RUBRIC.md`, the
  `scores` block of `rubric/scorecard.schema.json`, and the short
  "Quality bar" in `builder/CLAUDE.md.tmpl`.
