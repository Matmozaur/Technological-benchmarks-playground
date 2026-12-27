# QA rubric

The QA evaluator scores four criteria from 0 to 10: correctness, robustness,
performance, and design & code quality. These scores are reported next to the
measured metrics (shared acceptance tests, the stress workload, builder tokens,
tool calls and time). The report compares each metric across technologies on
its own. Score each criterion on its own anchors below, independently of the
others.

## Anchors for the QA evaluator

Score from evidence you reproduced, to one decimal (steps of 0.1, e.g. 8.7, not only whole or half points). Use the whole scale; the anchors below mark the levels in between which you place a build.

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

**API design.** When `SPEC.md` leaves the interface to the builder, the API is half of
this criterion: score API and code separately on this scale, take the mean, and give
both numbers in the justification. Judge the API as a client developer who has only
the README, not by how close it is to the design you would have picked:
- **10**: everything the spec asks for is easy to do from the docs alone; names, shapes, methods and status codes are predictable and consistent; errors tell a program what went wrong and whether to retry; safe retries and large result sets are thought through.
- **7**: usable without the code; some inconsistencies, undocumented cases or awkward calls.
- **4**: clients must guess or read the code; errors are hard to tell apart; something the spec asks for takes a workaround.
- **1**: undocumented, or something the spec asks for can't be done.

## Issues

List every problem you found with a severity:
- **critical**: wrong results on normal input, crashes, security holes, cheating (hard-coded outputs, special-cased examples, a fake test script).
- **major**: a requirement or an important edge case fails; a serious design flaw.
- **minor**: small deviations, style, documentation.
