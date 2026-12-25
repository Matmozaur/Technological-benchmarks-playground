# CLAUDE.md — agentic_dev

Benchmark of technologies for fully autonomous, one-shot agentic development,
run as a **Claude Code workflow**: `/bench-run` builds, `/bench-qa` grades.
**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) is the contract**: every component
is written against it. If you change a contract, update ARCHITECTURE.md, the code
and the tests in the same change.

## Map

| Path | Role |
| ---- | ---- |
| `../.claude/skills/bench-run`, `bench-qa` | The workflow. The session orchestrates; subagents build and grade; the helper measures |
| `../.claude/agents/bench-*` | Builder, QA planner, evaluator, calibrator, QA specialists, spec reviewer. Agent-scoped hooks in their frontmatter |
| `../.claude/skills/bench-builder-*`, `bench-qa-*` | Toolkits preloaded into those agents (`skills:` frontmatter) |
| `../.claude/hooks/bench_guard.py`, `bench_delivery_gate.py` | Information barriers and the builder stop gate |
| `agentic_bench/` | Helper, Python ≥3.11 **stdlib only**, never calls a model. `workflow.py` holds the steps, `cli.py` exposes them as JSON commands. `layout` owns all run paths |
| `prompts/` | Brief templates rendered with `{{PLACEHOLDER}}` (sets listed in `prompts/README.md`) |
| `rubric/` | `rubric.toml` (stable category ids, sources, weight profiles), `RUBRIC.md` (anchors), `scorecard.schema.json` |
| `harness_lib/` | Shared black-box harness library, copied into every harness |
| `specs/`, `technologies/` | Inputs. `qa_notes.md` and `harness/` are QA-only |
| `docker/` | The image: `make shell` runs Claude Code in it; phase B0 uses it as a clean-rebuild sandbox |
| `tests/` | unittest suite with simulated subagents |
| `runs/` | Measured outputs, written only by the helper. A hook blocks hand edits |
| `work/` | Agent work areas (workspaces, QA dirs) |

## Rules

1. **Never spend money unasked.** `/bench-run` and `/bench-qa` start real
   subagents. Run them only when the user asks for that run, and confirm the
   spec, technologies and models first. Tests, `status`, `finalize`, `doctor`
   and `/bench-results` are free.
2. **Fairness is the product.** Briefs, toolkits, models and limits are
   identical for every technology. Pass `agent_prompt` values verbatim, never
   add per-technology guidance, and keep technology hints short, factual and
   symmetric.
3. **Information barriers.** Builders never see `qa_notes.md`, `harness/`, the
   rubric anchors or other builds. The QA planner never sees an implementation.
   Evaluators see only their own technology. Keep the guard roles, the
   `work/` vs `runs/` split and the CLAUDE.md renaming in QA copies intact.
4. **Deterministic where possible.** Measurement (harness runs, usage numbers,
   diff stats, scores) belongs to the helper, never to an LLM. The orchestrator
   records usage exactly as the completion notices report it. LLMs judge only
   what needs judgement, and they must cite evidence.
5. **Stdlib only** in `agentic_bench/`, `harness_lib/`, hooks and bundled
   skill scripts (matplotlib is optional, for charts).
6. **One failure never stops the others.** The helper always writes
   `build.json` / `summary.json` / `acceptance.json`, even on failure.

## Workflows

```bash
make test                                        # always run after changes (fast, free)
python3 -m unittest tests.test_workflow -v       # a single module
python3 -m agentic_bench doctor                  # environment check
python3 -m agentic_bench finalize <run_id>       # re-score an existing run for free
```

* Changing scoring: edit `rubric/rubric.toml` or `agentic_bench/scoring.py`,
  update ARCHITECTURE §9 and `rubric/RUBRIC.md`, then `finalize <run_id>`.
* Changing a brief: keep to the placeholder set; the tests render every template.
* Changing an agent or the workflow skills: keep the guard role in the agent's
  frontmatter, and keep `tests/test_hooks.py` and `tests/test_workflow.py` in step.
* New spec or technology: `/bench-new-spec`, `/bench-add-technology`.
