# CLAUDE.md — agentic_dev

Benchmark of technologies for fully autonomous, one-shot agentic development.
**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) is the contract**: every component
(orchestrator, prompts, plugins, harness library, specs, image) is written against
it. If you change a contract, update ARCHITECTURE.md, the code and the tests in
the same change.

## Map

| Path | Role |
| ---- | ---- |
| `agentic_bench/` | Orchestrator, Python ≥3.11 **stdlib only**. Shared modules: `config`, `util`, `layout` (all run paths, nothing else hard-codes them), `spec`. Phases: `build`, `harness`, `qa`, `scoring`, `report`. Plumbing: `sandbox`, `claude_runner`, `technologies`, `scorecard` |
| `prompts/` | Templates rendered with `{{PLACEHOLDER}}`. The allowed placeholders per template are listed in `prompts/README.md`. A template must render with no leftovers |
| `rubric/` | `rubric.toml` holds category ids, sources and weight profiles (ids are stable, scoring depends on them). `RUBRIC.md` holds the anchors. `scorecard.schema.json` |
| `plugins/builder-toolkit` | Loaded into every builder session: self-extension, delivery contract (+ Stop hook), traceability, debugging |
| `plugins/qa-toolkit` | Loaded into every QA session: skills, subagents, scripts, and `harness_lib/` (the shared harness library) |
| `plugins/agentic-bench` | Operator plugin for humans (enabled for this repo) |
| `specs/` | Requirement specs. `SPEC.md` is visible to builders. `qa_notes.md` and `harness/` are visible to QA only |
| `technologies/` | One TOML profile per technology |
| `docker/` | The sandbox image (`make image`) |
| `tests/` | unittest suite. `tests/fake_claude.py` stands in for `claude` |
| `runs/` | Outputs, gitignored. Never hand-edit them: a hook blocks it |

## Rules

1. **Never spend money unasked.** `run`, `build`, `qa` and `make smoke` start
   real Claude sessions. Only start them when the user explicitly asks for a run,
   and confirm the spec, technologies, models and budgets first. Everything else
   (tests, score, report, status, doctor) is free.
2. **Fairness is the product.** Prompts, toolkit plugins, limits and the image
   are identical for every technology. Technology hints stay short, factual and
   symmetric. Don't add guidance that helps one ecosystem more than another.
3. **Information barriers.** Builders must never see `qa_notes.md`, `harness/`,
   the rubric anchors or other builds. Phase-A QA must never see an
   implementation. Copies for QA rename `CLAUDE.md` → `CLAUDE.builder.md`, and in
   local mode agent work dirs live outside the repo. Preserve all of this.
4. **Deterministic where possible.** Measurement (harness runs, cost, tokens,
   diff stats) is done by the orchestrator, never by an LLM. LLMs judge only what
   needs judgement, and they must cite evidence.
5. **Stdlib only** in `agentic_bench/`, `harness_lib/`, hooks and bundled
   scripts (matplotlib is optional, for charts).
6. Keep the orchestrator robust: one technology failing must never crash the others.
   Always write `build.json` / `summary.json` / `acceptance.json`, even on failure.

## Workflows

```bash
make test                                        # always run after changes (fast, free)
python3 -m unittest tests.test_scoring -v        # a single module
make validate-plugins                            # after editing plugins
python3 -m agentic_bench doctor                  # environment check
```

* Changing scoring: edit `rubric/rubric.toml` (weights, objective parameters) or
  `agentic_bench/scoring.py`, update ARCHITECTURE §9 and `rubric/RUBRIC.md`, then
  re-score an existing run for free with `python3 -m agentic_bench score <run_id>`
  followed by `report <run_id>`.
* Changing a prompt: keep to the placeholder set. The tests render every template.
* New spec or technology: use `/agentic-bench:new-spec` and
  `/agentic-bench:add-technology`.
* `tests/fake_claude.py` implements scripted behaviour per role and phase, with
  scenarios selected by `FAKE_CLAUDE_SCENARIOS="python=good,go=buggy"`. When you
  add a phase or output file, teach the fake about it too, so the end-to-end test
  keeps covering it.
