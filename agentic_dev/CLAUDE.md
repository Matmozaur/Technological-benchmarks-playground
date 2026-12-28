# CLAUDE.md — agentic_dev

Benchmark of technologies for fully autonomous, one-shot agentic development,
run as a **Claude Code workflow**: `/bench-run` builds, `/bench-qa` grades, `/bench-full` does both and reports.
**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) is the contract.** If you change a
contract, update ARCHITECTURE.md, the code and the tests in the same change.

## Map

| Path | Role |
| ---- | ---- |
| `../.claude/skills/bench-run`, `bench-qa` | The two flows. The session orchestrates, subagents build and grade, the helper measures |
| `../.claude/skills/bench-full` | Chains the two flows and the report; holds no rules of its own |
| `../.claude/agents/bench-builder.md`, `bench-qa-evaluator.md` | The only two benchmark subagents. Guard role in their frontmatter |
| `../.claude/skills/bench-builder-*`, `bench-qa-*` | Toolkits preloaded into those agents (`skills:` frontmatter) |
| `../.claude/hooks/bench_guard.py` | Information barriers (roles `builder`, `qa`) |
| `agentic_bench/` | Helper, Python ≥3.11 **stdlib only**, never calls a model. `workflow.py` = the steps, `cli.py` = JSON commands, `layout.py` = all run paths, `compare.py` → `results.json`, `spread.py` → repeated runs, `report.py` + `charts.py` → report and SVG charts |
| `prompts/` | `builder.md`, `qa.md` brief templates (`{{PLACEHOLDER}}`, see `prompts/README.md`) |
| `rubric/` | `rubric.toml` (the four QA criteria, QA score weights, issue penalties, perf score), `RUBRIC.md` (QA anchors) |
| `harness_lib/` | Shared black-box harness library, copied into every harness run |
| `specs/`, `technologies/` | Inputs. `specs/*/harness/` is QA-only. Specs are local-only (gitignored) unless the user opts one in |
| `docker/` | The image for `make shell` |
| `tests/` | unittest suite, simulated subagents |
| `runs/` | Measured outputs, written only by the helper. A hook blocks hand edits |
| `work/` | Agent work areas |

## Rules

1. **Never spend money unasked.** `/bench-run`, `/bench-qa` and `/bench-full` start real
   subagents. Run them only when the user asks for that run. Tests, `status`,
   `finalize`, `doctor` and `/bench-results` are free.
2. **Fairness is the product.** Briefs, toolkits, models and limits are identical
   for every technology. Pass `agent_prompt` values verbatim; keep technology hints
   short, factual and symmetric.
3. **Information barriers.** Builders never see `harness/`, the rubric anchors or
   other builds. Evaluators see only their own technology. Keep the guard roles,
   the `work/` vs `runs/` split and the CLAUDE.md renaming in QA copies intact.
4. **Measure, don't judge, where possible.** Harness runs, usage numbers and the
   comparison belong to the helper. Every metric is reported and compared on its
   own; the **only composite is the QA score** (weighted mean of the evaluator's
   correctness, robustness minus a lag penalty, and design, plus the issues score;
   weights in `rubric/rubric.toml`, computed in `compare.qa_score`). Performance is
   reported metric by metric in its own section, with no performance composite, outside the QA score.
   **No overall ranking.** Tool calls and time are recorded exactly as the completion notices report them,
   tokens and cost come from the builder's transcript (`usage.py`; the notice's token number is only the final context size),
   and the exact model ID exactly as the subagent's `MODEL_ID:` line reports it (missing = `null`, never guessed).
   Defaults: builder `sonnet`, QA `opus`, effort `medium` (`config.toml`).
5. **Keep it small.** Two flows, two subagents, four specs, one report. Add a metric
   only if it tells technologies apart in a way that matters.
6. **Stdlib only** in `agentic_bench/`, `harness_lib/`, hooks and skill scripts.
7. **One failure never stops the others.** The helper always writes `build.json`
   and `summary.json`, even on failure.

## Workflows

```bash
make test                                        # always run after changes (free)
python3 -m unittest tests.test_workflow -v       # a single module
python3 -m agentic_bench doctor                  # environment check
python3 -m agentic_bench finalize <run_id>       # regenerate results.json and the report for free
python3 -m agentic_bench remeasure <run_id>      # tokens, cost, LOC again (then finalize), free
python3 -m agentic_bench spread <series>         # median and range over repeated runs, free
```

* Changing metrics or charts: edit `agentic_bench/compare.py`, `report.py` or
  `charts.py`, update ARCHITECTURE §9, then `finalize <run_id>` and look at `report.html`.
* Changing a brief: keep to the placeholder set; `tests/test_workflow.py` renders both.
* Changing an agent or a workflow skill: keep its guard role and `tests/test_hooks.py` in step.
* New spec: `/bench-new-spec`. New technology: copy a `technologies/*.toml`.
