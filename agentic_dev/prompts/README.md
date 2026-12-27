# prompts/

The briefs of the two benchmark subagents. `agentic_bench/workflow.py` renders them
with `util.render()` and writes the result to `BRIEF.md`. The orchestrating session
then hands the agent a fixed message (`workflow.agent_prompt()`):
`WORKSPACE: <dir>` / `BRIEF: <file>`. A rendered brief must contain no leftover
`{{PLACEHOLDER}}`; `tests/test_workflow.py` renders both.

| Template | Agent | Placeholders |
| --- | --- | --- |
| `builder.md` | `bench-builder` | `TECH_LABEL`, `TECH_HINTS` (the profile's hint), `WORKSPACE`, `REPO` (absolute repo path, for the delivery checker), `ENVIRONMENT` (inside the image or on a developer machine) |
| `qa.md` | `bench-qa-evaluator` | `TECH_LABEL`, `WORKSPACE`, `CATEGORIES` (bullets of the four QA criteria), `HARNESS_SUMMARY` (clean rebuild, tests, acceptance, perf), `SPEC_NOTES` (implied requirements, open interface; empty for other specs) |

The scorecard repair message is generated in `workflow.qa_record()`.

## Principles

1. **Identical for every technology.** Only `TECH_*` differs between builders. Never
   add guidance that helps one ecosystem more than another.
2. **Fully autonomous.** Nobody answers. The agent decides, writes down its
   assumptions and finishes.
3. **Information barriers.** The builder brief says only *that* QA tests hidden
   black-box behaviour, robustness, performance and design. It never shows the
   harness or the rubric anchors.
4. **Hard to game.** Builders must not hard-code outputs, special-case examples
   or misreport anything. QA treats that as critical.
5. **Lean.** Brief tokens count toward the builder's cost. Detail belongs in the
   `bench-builder-*` and `bench-qa-*` skills.
