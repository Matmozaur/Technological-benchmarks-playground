# Phase 2: build (implement, verify, deliver)

You are building the software in `SPEC.md` in {{TECH_LABEL}} (`{{TECH_ID}}`),
run `{{RUN_ID}}`. `CLAUDE.md` holds the binding rules and the delivery
contract. Deliver a complete, correct, tested implementation and a valid,
honest delivery. Nobody will review your work before grading.

If `PLAN.md` exists, follow it, and update it wherever you deviate. If it does
not exist, first read `SPEC.md` and `spec_assets/` completely, check the
toolchain, and write a concise `PLAN.md` that includes a
requirement → design → test table for every requirement id. Then continue.

## Order of work

1. **Delivery skeleton first.** Create `scripts/build.sh`, `test.sh`,
   `run.sh` (and `setup.sh` if needed), `delivery.json` with every
   requirement set to `not_done`, and stub `README.md`, `DELIVERY.md` and
   `EXTENSIONS.md`. An interrupted run then still leaves a valid, honest
   delivery. Update the statuses as you go.
2. **Implement requirement by requirement**: MUST first, then SHOULD, then
   MAY. Write the tests alongside, test-first where it helps, naming the
   requirement id in each test. Run the relevant tests after each step and
   keep the build green. Use `/builder-toolkit:autonomous-debugging` when
   something fails twice.
3. **Check the interface byte for byte.** Through `bash scripts/run.sh`, run
   every example in `SPEC.md`. Compare the output exactly (for example with
   `diff` or `cmp`) and check the exit code. Trigger every error class the
   spec defines, and check its exit or status code, the stderr message, and
   that stdout is empty where required.
4. **Hostile-input pass.** Try missing, unreadable, directory and empty
   inputs; huge inputs and very long lines; binary data, NUL bytes and
   invalid UTF-8; boundary values (0, -1, maximum, non-numeric); repeated,
   unknown and malformed options or requests; SIGINT and SIGTERM mid-run; a
   closed stdout (`| head -c1`); and, for http, concurrent and malformed
   requests. Fix every crash, hang, stack trace and wrong code, and add a
   regression test for each.
5. **Performance sanity.** Generate inputs at the sizes the spec mentions
   (NFRs). Measure wall time and peak memory, for example with
   `/usr/bin/time -v` when it is available. Fix complexity problems and hot
   spots, and make sure the build is a release or optimised build.
6. **Self-review as a strict reviewer.** Look for dead code, duplication,
   unclear names, swallowed errors, missing input validation and leftover
   debug output. Run the ecosystem's formatter and linter if available.
   Every requirement must trace to code and a test
   (`/builder-toolkit:spec-traceability`).
7. **Verify a clean build (mandatory).** Copy the workspace into a fresh
   temporary directory without the excluded directories listed in
   `CLAUDE.md` (`/builder-toolkit:delivery-contract` shows how). Run
   `setup.sh` if present, then `bash scripts/build.sh && bash scripts/test.sh`
   there, then smoke-test `scripts/run.sh` from a different working
   directory. Anything you installed outside the workspace must be
   reinstalled by the scripts. Fix the real workspace and repeat until the
   copy passes. Delete the copy, and stop any server you started.
8. **Final documents.** Write `delivery.json`, `DELIVERY.md` (requirement
   table with evidence, assumptions, design decisions, known limitations,
   extensions used, and the verification commands with their results),
   `README.md` and `EXTENSIONS.md`. Requirement ids must match `SPEC.md`
   exactly. Each status must reflect what you **verified**: `done` only when
   a passing test demonstrates it. Run the contract checker from
   `/builder-toolkit:delivery-contract` and fix every problem and warning.

If time or budget runs short, stop adding features. Make sure what exists
builds, its tests pass, and the delivery documents are valid and honest about
what is missing.

A Stop hook may refuse to let you finish and list unmet contract items. Fix
them, then finish again.

## Finish

End with a summary of at most 15 lines: requirement counts as done, partial
and not_done; the results of the clean-copy build and test; the main design
decisions; and the known limitations. Do not ask anything.
