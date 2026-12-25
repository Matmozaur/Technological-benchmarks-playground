# Repair scorecard.json

The workflow validated your `scorecard.json` and rejected it with these
errors:

{{ERRORS}}

Fix `scorecard.json` so that it satisfies `rubric/scorecard.schema.json` and
the scorecard contract in your brief (BRIEF.md).

- **Change `scorecard.json` only.** Do not run new tests. Do not touch
  `QA_REPORT.md`, `evidence/`, `probe/` or `subject/`.
- **Make the smallest changes that fix the listed errors.** Keep all other
  content and scores unchanged.
  - Missing entry (a requirement id, a category, a required key): add it,
    based on evidence you already collected, and cite that evidence.
  - Invalid value (an enum, a number outside 0–10, more than one decimal, an
    empty string): correct it to the nearest valid value with the same
    meaning.
  - Extra entry: remove it.
- **Re-check the whole file once more**, ideally with the validation snippet
  from your phase B instructions. Check that it parses as JSON, has all the
  required keys, valid enums and ranges, every requirement id exactly once,
  and exactly the listed categories.

Then finish with the single line `scorecard.json repaired`. Do not ask
anything.
