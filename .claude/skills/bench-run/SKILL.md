---
name: bench-run
description: Build half of the agentic_dev benchmark - one spec, several technologies, one isolated one-shot bench-builder subagent per technology in parallel, then record each build. Use when the user asks to benchmark or compare technologies for agentic development on a spec, e.g. "/bench-run log-analyzer python go rust".
argument-hint: <spec> <tech> [<tech> ...] [model=sonnet] [effort=medium] [repeat=1]
---

# /bench-run: build one spec in every technology

Arguments: `$ARGUMENTS` = `<spec> <tech>... [model=<sonnet|opus|haiku|fable>] [effort=<low|medium|high|xhigh|max>] [repeat=<N>]`.
Specs are the directories in `agentic_dev/specs/` (`smoke-wordfreq`, `log-analyzer`, `meeting-rooms`, `team-chess`).
Defaults: `build.model` (sonnet) and `build.effort` (medium) in `agentic_dev/config.toml`.
`repeat=N` builds everything N times, as N runs, to show the spread; it costs N times as much.

You orchestrate. You never write or read build code, and every technology gets
exactly the same treatment. Helper commands run from `agentic_dev/` and print JSON;
an `error` key means stop and report it.

1. **Confirm** in one line what starts (spec, technologies, model, effort, and the number of builders if repeated): it costs
   money. Ask only if something is missing. Unless the session runs in auto mode
   or inside the `agentic-bench` image with permissions skipped, warn that
   builders will raise many permission prompts.
2. **Create the run:**
   `cd agentic_dev && python3 -m agentic_bench init --spec <spec> --tech <tech>... --model <model> --effort <effort>`
   (omit `--model` / `--effort` for the defaults). Use the returned `builder_model`
   and `builder_effort` below. With `repeat=N` add `--repeat N`: the answer then has a
   `series` and a list of `runs`; do steps 3 to 5 for all of them, with `max_parallel`
   counting the builders of all runs together.
3. **Start the builders.** For each technology call the Agent tool with
   `subagent_type: bench-builder`, `model: <builder_model>`, `effort: <builder_effort>`,
   `description: build <tech>`,
   `run_in_background: true`, and `prompt:` its `agent_prompt` **verbatim**.
   At most `max_parallel` at once. The moment a builder's result reaches you (its hand-back
   message or its completion notice, whichever comes first), start the next in that same turn:
   never wait for usage numbers or for the user to ask. Don't poll,
   message or inspect builders while they work.
4. **Record each one** when its completion notice arrives, with the notice's numbers
   and the exact model ID from the `MODEL_ID: <id>` line at the end of the builder's
   result:
   `python3 -m agentic_bench record-build <run_id> <tech> --status completed --tokens <total_tokens> --tool-uses <tool_uses> --duration-ms <duration_ms> --model-id <id>`
   Leave `--model-id` out if the result has no such line (it is then recorded as
   null); never fill it in from the alias or your own model.
   Use `--status failed`, `stopped` or `max_turns` if it didn't finish normally.
   Never invent numbers or fix a build. The helper reads the real token use and cost from
   the builder's transcript; if it answers `no transcript found`, tell the user.
5. **Report:** `python3 -m agentic_bench status <run_id>` as a short table, then
   suggest the next step, ideally in a fresh session with another model:
   `/bench-qa <run_id>` (QA defaults to opus), once per run of a series.
