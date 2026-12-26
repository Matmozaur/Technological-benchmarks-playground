---
name: bench-run
description: Build half of the agentic_dev benchmark - one spec, several technologies, one isolated one-shot bench-builder subagent per technology in parallel, then record each build. Use when the user asks to benchmark or compare technologies for agentic development on a spec, e.g. "/bench-run log-analyzer python go rust".
argument-hint: <spec> <tech> [<tech> ...] [model=opus]
disable-model-invocation: true
---

# /bench-run: build one spec in every technology

Arguments: `$ARGUMENTS` = `<spec> <tech>... [model=<sonnet|opus|haiku|fable>]`.
Specs are the directories in `agentic_dev/specs/` (`smoke-wordfreq`, `log-analyzer`, `booking-service`, `meeting-rooms`).
Default model: `build.model` in `agentic_dev/config.toml`.

You orchestrate. You never write or read build code, and every technology gets
exactly the same treatment. Helper commands run from `agentic_dev/` and print JSON;
an `error` key means stop and report it.

1. **Confirm** in one line what starts (spec, technologies, model): it costs
   money. Ask only if something is missing. Unless the session runs in auto mode
   or inside the `agentic-bench` image with permissions skipped, warn that
   builders will raise many permission prompts.
2. **Create the run:**
   `cd agentic_dev && python3 -m agentic_bench init --spec <spec> --tech <tech>... --model <model>`
3. **Start the builders.** For each technology call the Agent tool with
   `subagent_type: bench-builder`, `model: <model>`, `description: build <tech>`,
   `run_in_background: true`, and `prompt:` its `agent_prompt` **verbatim**.
   At most `max_parallel` at once; start the next when one finishes. Don't poll,
   message or inspect builders while they work.
4. **Record each one** when its completion notice arrives, with the notice's numbers:
   `python3 -m agentic_bench record-build <run_id> <tech> --status completed --tokens <total_tokens> --tool-uses <tool_uses> --duration-ms <duration_ms>`
   Use `--status failed`, `stopped` or `max_turns` if it didn't finish normally.
   Never invent numbers or fix a build.
5. **Report:** `python3 -m agentic_bench status <run_id>` as a short table, then
   suggest the next step, ideally in a fresh session with another model:
   `/bench-qa <run_id> model=sonnet`.
