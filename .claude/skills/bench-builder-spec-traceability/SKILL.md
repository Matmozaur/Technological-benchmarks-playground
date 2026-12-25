---
name: bench-builder-spec-traceability
description: Track every SPEC.md requirement ID (FR/NFR/IR/SR/OR) from spec to code to tests, and generate the DELIVERY.md requirements checklist with honest done/partial/not_done status and evidence. Bundles req_matrix.py, which prints a coverage table and gaps. Use when planning against SPEC.md, after implementing or testing a requirement, and when writing DELIVERY.md or delivery.json.requirements.
argument-hint: "[workspace-dir] [--markdown|--json|--fail-on-gaps]"
---

# Spec traceability

QA grades requirement by requirement, against the IDs in `SPEC.md`. Every ID
needs three things: code that implements it, a test that proves it, and an
honest row in `DELIVERY.md`. A requirement without a row counts as a delivery
problem (the Stop hook blocks on it). A requirement claimed `done` that fails
QA costs more than one reported as `partial`.

## Requirement lines

The orchestrator parses `SPEC.md` lines of this exact form (outside code fences):

```
- **FR-1** (MUST) The CLI reads text from FILE or stdin.
```

The ID is 2–4 capital letters, a dash and a number, optionally with a `.n`
suffix. The prefixes are `FR` functional, `NFR` non-functional,
`IR` interface, `SR` security and `OR` operability. The priority is MUST,
SHOULD or MAY, and MUST is the default. Text in the `## Interface` section
binds you even when no ID points at it, because QA's black-box tests are
written from it.

## Conventions (stay technology-neutral)

- **Code**: put the ID in a comment next to the main implementation point,
  e.g. `// FR-3: output ordering`, `# FR-3: output ordering` or
  `/* FR-3 */`. One or two tags per requirement are enough. Do not tag every
  line.
- **Tests**: name the ID in the test, either in a comment or docstring
  (`FR-3`) or in the identifier (`test_fr_3_sorts_ties_by_word`). Test at
  least one *invalid-input* case for every requirement that defines errors or
  exit codes.
- **NFRs** (performance and memory): add a quick, small-scale check, such as
  a streaming test or a timing guard with generous bounds. Record how you
  verified it. Do not ship a test that takes minutes.
- Keep the same three statuses everywhere: `done`, `partial`, `not_done`.

## Coverage matrix

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/req_matrix.py" .                 # table + gaps
python3 "${CLAUDE_SKILL_DIR}/scripts/req_matrix.py" . --markdown      # DELIVERY.md checklist skeleton
python3 "${CLAUDE_SKILL_DIR}/scripts/req_matrix.py" . --json          # machine-readable
python3 "${CLAUDE_SKILL_DIR}/scripts/req_matrix.py" . --fail-on-gaps  # exit 1 on code/test/DELIVERY gaps
```

The script skips dependency and build directories and treats files under
`test/`, `tests/`, `spec/`, `__tests__/` or named like `test_*`, `*_test.*`,
`*.test.*`, `*.spec.*` or `*Test.*` as tests.

## Workflow

1. **Planning:** list every ID in `PLAN.md` together with where it will
   live (module or function) and how it will be tested. Settle ambiguous
   requirements by picking the most literal reading of `SPEC.md` and noting
   the interpretation.
2. **While building:** tag code and tests as you go, and run the matrix
   after each milestone.
3. **Finishing:**
   - Run your tests and decide each status from the evidence:
     - `done`: implemented, tested and passing.
     - `partial`: some behaviour is missing or untested. Say which part in *Notes*.
     - `not_done`: not attempted, or not working.
   - Generate the skeleton with `--markdown`, paste it under
     `## Requirements checklist` in `DELIVERY.md`, and replace every `TODO`.
     The *Implemented in* and *Tested by* columns must point at real files
     and tests.
   - Mirror the statuses in `delivery.json` as `"requirements": {"FR-1": "done", ...}`.
   - List every `partial` or `not_done` item in `known_limitations`, with
     its reason.
   - Re-run the matrix. No ID may show `DLV NO`.

## Checklist row format

```markdown
| ID | Priority | Status | Implemented in | Tested by | Notes |
| -- | -------- | ------ | -------------- | --------- | ----- |
| FR-4 | MUST | done | src/cli.x `parse_top` | tests/cli_test.x `fr_4_top_limits_output`, `fr_4_top_zero_is_usage_error` | |
| NFR-1 | SHOULD | partial | src/count.x streaming reader | tests/perf_test.x (20 MB smoke) | 200 MB target not measured in CI |
```
