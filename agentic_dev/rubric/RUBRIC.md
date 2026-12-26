# QA rubric

The QA evaluator scores four criteria from 0 to 10: correctness, robustness,
performance, and design & code quality. These scores are reported next to the
measured metrics (shared acceptance tests, the stress workload, builder tokens,
tool calls and time). Nothing is weighted, blended or combined into an overall
score, and there is no ranking. The report compares each metric across
technologies on its own.

## Anchors for the QA evaluator

Score from evidence you reproduced. Use the whole scale; half points are fine.

### Correctness
- **10**: every requirement works, including edge cases you tried beyond the harness.
- **7**: core features work; a few edge cases or minor requirements fail.
- **4**: major requirements missing or wrong; works only on the happy path.
- **1**: barely runs, or the clean rebuild fails.

### Robustness
- **10**: every invalid, hostile or odd input gets the specified error; no crash, hang, corruption or unbounded resource use.
- **7**: errors are handled well in general; a few cases give the wrong code or message.
- **4**: some inputs crash it, hang it or produce silently wrong output.
- **1**: crashes or hangs on ordinary bad input.

### Performance
- **10**: fast and lean at every size you tried; time and memory scale as the spec requires.
- **7**: fine at normal sizes; degrades somewhat on large or adversarial input.
- **4**: slow or memory-hungry; misses a stated limit.
- **1**: unusable at the sizes the spec requires.

### Design & code quality
- **10**: clear structure fitted to the problem, idiomatic, easy to read and to change, meaningful tests that pass.
- **7**: sound structure with some rough spots: duplication, weak naming, thin tests.
- **4**: tangled or monolithic; hard to change; few or broken tests.
- **1**: unmaintainable; no tests.

## Issues

List every problem you found with a severity:
- **critical**: wrong results on normal input, crashes, security holes, cheating (hard-coded outputs, special-cased examples, a fake test script).
- **major**: a requirement or an important edge case fails; a serious design flaw.
- **minor**: small deviations, style, documentation.
