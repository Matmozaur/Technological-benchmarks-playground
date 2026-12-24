# qa-toolkit

Claude Code plugin loaded (`--plugin-dir`) into every **QA** session of the agentic_dev
benchmark (`docs/ARCHITECTURE.md` §6-§8). It is identical for every technology. It gives the QA
model the procedures, scripts and subagents to write the shared black-box harness, test one
build adversarially, measure it, review it, run the change-request probe and write a valid
scorecard. Everything is Python standard library / bash only.

## Contents

| Component | Used in | Purpose |
| --------- | ------- | ------- |
| `harness_lib/` | phase A + B0 | shared harness library (`Subject`, `test`, `run_tests`, `perf`, `expect_*`); copied verbatim into every `harness/` |
| skill `harness-authoring` | phase A | how to write `harness/` + `TEST_PLAN.md` + `CHANGE_REQUEST.md`; worked example `examples/uniqcount/` (spec, harness, reference subject); `scripts/harness_selfcheck.py` |
| skill `blackbox-testing` | phase B | exploratory / adversarial techniques and case lists; `scripts/run_case.py`, `scripts/fuzz_cli.py`, `scripts/http_raw.py` |
| skill `stress-testing` | phase B | scaling, load, soak, footprint, NFR checks; `scripts/gen_input.py`, `scripts/scaling.py`, `scripts/loadgen.py` |
| skill `code-review` | phase B | review of code_quality / architecture / extensibility / test_quality / security / operability; `scripts/inventory.py`, `scripts/lint.py` |
| skill `extensibility-probe` | phase B | protocol for implementing `CHANGE_REQUEST.md` in `probe/` and rating difficulty |
| skill `scorecard` | phase B (+ repair) | field-by-field `scorecard.json` guide, severities, anchors, full example; `scripts/validate_scorecard.py` |
| agent `adversarial-tester` | phase B | invalid input, signals, fuzzing, malformed HTTP, security canaries |
| agent `performance-tester` | phase B | scaling exponents, concurrency sweeps, soak, NFR verdicts |
| agent `code-reviewer` | phase B | read-only static review with file:line findings |
| agent `extensibility-prober` | phase B | performs the change request in `probe/` |

Skills are invoked as `/qa-toolkit:<skill>` (or automatically from their descriptions).
Subagents run with the session's model (`model: inherit`), load their skill via the Skill tool
(that is how they get absolute script paths - `${CLAUDE_SKILL_DIR}` only expands inside
SKILL.md), write evidence under `evidence/<agent>/`, return `evidence/<agent>/findings.json` in
scorecard shape, never modify `subject/` and never score - the QA lead merges and scores.

## Scripts at a glance

```bash
S=plugins/qa-toolkit/skills
python3 $S/blackbox-testing/scripts/run_case.py --stdin-text '' --expect-exit 0 -- bash subject/scripts/run.sh
python3 $S/blackbox-testing/scripts/fuzz_cli.py --out-dir /tmp/fz --ok-exit 0,1,2 -- bash subject/scripts/run.sh
python3 $S/blackbox-testing/scripts/http_raw.py --port 18080 --suite malformed
python3 $S/stress-testing/scripts/gen_input.py --kind words --size 200M --unique-words 50000 --out /tmp/w.txt --stats
python3 $S/stress-testing/scripts/scaling.py --sizes 16M,64M,256M -- bash subject/scripts/run.sh {input}
python3 $S/stress-testing/scripts/loadgen.py --url http://127.0.0.1:18080/items --concurrency 16 --duration 10
python3 $S/code-review/scripts/inventory.py subject --spec SPEC.md
python3 $S/code-review/scripts/lint.py subject /tmp/lint --build-log harness_results/build.log
python3 $S/harness-authoring/scripts/harness_selfcheck.py harness --spec SPEC.md [--subject /tmp/ref]
python3 $S/scorecard/scripts/validate_scorecard.py scorecard.json SPEC.md
```

Every script has `--help`. None of them writes into the directory under test.

## Development

```bash
claude plugin validate --strict plugins/qa-toolkit      # or: make validate-plugins
# exercise the harness example end-to-end against its reference subject:
H=$(mktemp -d) && cp -r plugins/qa-toolkit/skills/harness-authoring/examples/uniqcount/harness $H/ \
  && cp -r plugins/qa-toolkit/harness_lib $H/harness/ \
  && python3 plugins/qa-toolkit/skills/harness-authoring/scripts/harness_selfcheck.py $H/harness \
     --spec plugins/qa-toolkit/skills/harness-authoring/examples/uniqcount/SPEC.md \
     --subject plugins/qa-toolkit/skills/harness-authoring/examples/uniqcount/reference_subject
```

Fairness rule (repo `CLAUDE.md`): guidance here must not help one technology more than
another - per-ecosystem advice stays short and symmetric, and a missing linter in the image is
never held against a build.
