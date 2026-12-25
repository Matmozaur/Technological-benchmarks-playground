---
name: bench-run
description: Run the build half of the agentic_dev benchmark from this Claude Code session - one spec, several technologies, one isolated one-shot bench-builder subagent per technology in parallel, then record each build's delivery check and usage. Use when the user asks to benchmark, build or compare technologies/languages for agentic development on a spec, e.g. "/bench-run log-analyzer python go rust".
argument-hint: <spec> <tech> [<tech> ...] [model=opus]
disable-model-invocation: true
---

# /bench-run: build one spec in every technology

Arguments: `$ARGUMENTS`, read as `<spec> <tech>... [model=<sonnet|opus|haiku|fable>]`.
The spec is a name under `agentic_dev/specs/` (run `ls agentic_dev/specs` if
unsure). The default model is `build.model` in `agentic_dev/config.toml`.

You are the **orchestrator**. You never write code for the builds yourself, you
never read their workspaces while they run, and you give every technology
exactly the same treatment. All helper commands run from `agentic_dev/`, print
JSON and never call a model.

## 0. Confirm (this run costs real money)

If the user's message doesn't name the spec, the technologies and the builder
model, or if anything is ambiguous, ask once. Otherwise state in one line what
starts: spec, technologies, model, how many builders run at once. Then go on.
If the session isn't in a permissive mode (auto mode, or Claude Code running
in the `agentic-bench` image with `--dangerously-skip-permissions`), warn the
user that every builder will raise many permission prompts.

## 1. Create the run

```bash
cd agentic_dev && python3 -m agentic_bench init --spec <spec> --tech <tech>... --model <model>
```

Keep the printed JSON: `run_id`, `max_parallel` and, per technology, `id`,
`workspace` and `agent_prompt`. An `error` key means stop and report it.

## 2. Start the builders

For each technology call the Agent tool with:

- `subagent_type`: `bench-builder`
- `model`: the builder model
- `description`: `build <tech>`
- `prompt`: that technology's `agent_prompt`, **verbatim**. Add nothing:
  identical prompts are what make the comparison fair.
- `run_in_background`: true

Start up to `max_parallel` builders in one message; when one finishes, start
the next waiting one. Don't poll, don't read workspaces and don't message
builders while they work. You are notified when each one ends.

## 3. Record each build as it finishes

The completion notice of each builder carries its usage (`total_tokens`,
`tool_uses`, `duration_ms`). Record it right away, with the status
`completed`, or `failed` / `stopped` / `max_turns` if it didn't finish normally:

```bash
cd agentic_dev && python3 -m agentic_bench record-build <run_id> <tech> \
  --status completed --tokens <total_tokens> --tool-uses <tool_uses> --duration-ms <duration_ms> --model <model>
```

Never invent numbers. If the notice has no usage, omit those flags. Never
"fix" a build: a failed delivery is a result.

## 4. Report

When every technology is recorded, run
`cd agentic_dev && python3 -m agentic_bench status <run_id>` and show a short
table: technology, build status, delivery valid, tokens, minutes. Then tell
the user the next step, ideally in a **fresh session** with a different model:

```
/bench-qa <run_id> model=sonnet
```
