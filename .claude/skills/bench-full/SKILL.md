---
name: bench-full
description: The whole agentic_dev benchmark in one command - build one spec in several technologies (/bench-run), grade every build (/bench-qa), then write and explain the comparison report, without stopping in between. Use when the user asks for the full benchmark, the whole flow, or build plus QA plus report on a spec, e.g. "/bench-full team-chess python go rust". For only one half use bench-run or bench-qa.
argument-hint: <spec> [<tech> ...] [model=sonnet] [effort=medium] [qa_model=opus] [qa_effort=medium] [repeat=1]
---

# /bench-full: build, QA and report in one go

Arguments: `$ARGUMENTS` = `<spec | run_id> [<tech>...] [model=<alias>] [effort=<level>] [qa_model=<alias>] [qa_effort=<level>] [repeat=<N>]`.
`model` / `effort` are the builders', `qa_model` / `qa_effort` the evaluators'; the defaults are in
`agentic_dev/config.toml`.

This skill only chains `bench-run` and `bench-qa`. Their instructions are the rules: follow them in
full, and don't shorten or change a step here. Helper commands run from `agentic_dev/`
(`python3 -m agentic_bench ...`).

1. **Settle the arguments.**
   - The spec must be a directory in `agentic_dev/specs/`. If it isn't, list the ones there are and
     stop; for a new task, suggest `/bench-new-spec` first.
   - No technologies given: use those of the newest run in `python3 -m agentic_bench list`. If there
     is no run yet, ask.
   - A run id instead of a spec: continue that run (see below).
2. **Confirm once**, in one line, for both halves: spec, technologies, builder and QA model and effort,
   number of builders and evaluators (technologies × repeat, each). It costs money, and the command is
   the user's request for both halves, so don't ask again before QA.
3. **Build:** invoke the `bench-run` skill with
   `<spec> <tech>... [model=<model>] [effort=<effort>] [repeat=<N>]`, passing only what the user gave.
   Go on when every builder is recorded, instead of suggesting `/bench-qa`. Show the status table.
   A failed build doesn't stop the others and goes to QA like the rest; if no build
   succeeded, stop and report.
4. **QA:** invoke the `bench-qa` skill with `<run_id> [model=<qa_model>] [effort=<qa_effort>]`,
   again passing only what the user gave. With `repeat`, do it for each run of the series, one run after
   the other, so that the measurements never compete. It ends with `finalize`, which writes the report.
5. **Report:** tell the user that it is done, with the full path of `report.html` first. Then invoke the
   `bench-results` skill with the run id(s) and give its headline table, the major and critical issues
   and the caveats. For a series lead with `python3 -m agentic_bench spread <series>`.

Builders and evaluators run in the background, so the flow spans many turns: after each completion
notice do the next step, and end only after step 5 or an `error` you can't get past. Don't publish
(`make add`, `make deploy`) or commit anything.

**Continuing an interrupted run:** `python3 -m agentic_bench status <run_id>` shows what is recorded.
Never repeat a recorded build or scorecard. If a build isn't recorded and its builder is no longer running
in this session, say so and ask whether to grade only the recorded ones (`bench-qa` takes a
technology list) or to start a new run. With all builds recorded, go on with step 4, only for
the technologies without a QA result.
