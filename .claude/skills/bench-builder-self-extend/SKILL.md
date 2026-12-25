---
name: bench-builder-self-extend
description: How a one-shot builder extends its own tooling mid-run - project skills, subagents, MCP servers (.mcp.json), Claude Code plugins, system packages and language tools - with exact file formats, commands, when each takes effect, and how to log it in EXTENSIONS.md. Use while planning (prepare phase) or when a missing tool, missing docs or a repetitive multi-step procedure is slowing the build down.
---

# Self-extension

You may extend your own tooling during the run. It is optional and it costs
tokens. Skill descriptions and MCP tool schemas sit in context on every
turn, so extend only when the change clearly saves more effort than it
costs. Log every extension, because the benchmark records them
(`build.json.extensions`).

## Decision guide

| Situation | Extension | Takes effect |
| --------- | --------- | ------------ |
| You will repeat a multi-step procedure 3+ times (regenerate fixtures, run a conformance check, a release build) | **project skill**, ideally with a bundled script | immediately (hot-reloaded) |
| A large, separable task benefits from a fresh context (write black-box tests from SPEC.md, review a module against the spec) | **subagent** | next phase (new process) |
| You need current API docs for the toolchain or a library, and the network works | **MCP server** (`.mcp.json`) | next phase |
| A Claude Code plugin from a marketplace fits the job exactly | **plugin** (`--scope project`) | next phase |
| A system library, compiler or CLI tool is missing | **system package** (`sudo apt-get`) **plus** `scripts/setup.sh` | immediately |
| Formatting or linting would catch errors early | **language tool**, installed as a project dev dependency | immediately |

Do **not** extend for a one-off command, for a "might be useful" idea, or to
duplicate what you already have. Built-in WebFetch and WebSearch may already
cover documentation lookups, and Bash covers ad-hoc scripts.

Phases: in **prepare** (phase 1) you plan and add tooling. **Build**
(phase 2) is a *new process* resuming the same session, so anything marked
"next phase" added in prepare is live in build. If you add it during build,
it never loads, so add it in prepare.

## Project skill: `.claude/skills/<name>/SKILL.md`

```markdown
---
name: run-conformance
description: Runs the spec conformance checks for this project and summarises failures by requirement ID. Use after any change to parsing or output formatting, and before finishing.
---

# Run conformance checks

1. `bash "${CLAUDE_SKILL_DIR}/check.sh"`. It exits non-zero on the first
   failing case and prints the requirement ID.
2. For a failure, open the named fixture under `tests/fixtures/` and compare
   it with SPEC.md *Output*.
```

- The directory name is the skill name (kebab-case). The `description` says
  **what** the skill does and **when** to use it, because that is how the
  skill gets picked.
- Put helper scripts next to `SKILL.md` and call them via `${CLAUDE_SKILL_DIR}/...`.
- Invoke it with the Skill tool, or let it trigger from its description.

## Subagent: `.claude/agents/<name>.md`

```markdown
---
name: spec-test-writer
description: Writes black-box tests for SPEC.md requirements without reading the implementation. Use after a requirement's interface is settled.
tools: Read, Grep, Glob, Write, Edit, Bash
model: inherit
---

You write tests only from SPEC.md and the public interface (scripts/run.sh).
Name each test after the requirement ID it covers (e.g. fr_3_...). Never modify
production code. Report which IDs you covered.
```

Call it through the Agent tool. Its usage counts toward your budget.

## MCP server: `.mcp.json` at the workspace root

```json
{
  "mcpServers": {
    "context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]},
    "fetch":    {"command": "uvx", "args": ["mcp-server-fetch"]}
  }
}
```

- Prefer well-known **stdio** servers started with `npx -y <package>` or
  `uvx <package>`. Do not use servers that need credentials you do not have.
- The orchestrator passes `--mcp-config <workspace>/.mcp.json` when the file
  exists at launch. `.claude/settings.json` already contains
  `"enableAllProjectMcpServers": true`; keep it.
- **The network may be unavailable or slow.** Check first
  (`curl -sI https://registry.npmjs.org | head -1`), and pre-fetch the
  package in prepare so that phase 2 starts fast:
  `timeout 90 npx -y @upstash/context7-mcp </dev/null >/dev/null 2>&1 || true`
  or `uv tool install mcp-server-fetch`.
- Tools appear as `mcp__<server>__<tool>`. If a server fails to start, the
  session continues without it. Do not depend on it.

## Plugin (marketplace)

```bash
claude plugin marketplace add <owner/repo | git URL | local path>
claude plugin install <plugin>@<marketplace> --scope project
```

This needs the network, writes to `.claude/settings.json` and loads in the
next phase. Install only plugins whose purpose you can state in one
sentence.

## System packages (docker sandbox: user `agent`, passwordless sudo)

```bash
sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq <pkg>
```

QA builds your delivery in a **fresh container**, so every package you
install here must also go into `scripts/setup.sh`, which runs as root and is
idempotent. Set `"setup": "scripts/setup.sh"` in `delivery.json`. A package
missing from `setup.sh` means the clean build fails for QA.

## Language tools (linters, formatters, test runners)

Install them project-locally as dev dependencies, pinned in the project's
manifest or lockfile, so that `scripts/build.sh` reproduces them. Run them
while you develop. Do not make `scripts/test.sh` fail on style.

## Log every extension

`EXTENSIONS.md` (write `none` if you added nothing):

```markdown
| What | Kind | Why | Phase | Effect |
| ---- | ---- | --- | ----- | ------ |
| run-conformance | skill | 14 output-format cases re-run after every change | prepare | caught 3 ordering regressions |
| context7 | mcp | needed current API docs for the HTTP framework | prepare | used 4x; resolved a deprecated API |
| libssl-dev | apt (in setup.sh) | TLS crate needs headers | build | build compiles |
```

Mirror it in `delivery.json.extensions_used`, for example
`["skill:run-conformance", "agent:spec-test-writer", "mcp:context7", "plugin:<name>@<marketplace>", "apt:libssl-dev", "tool:<linter>"]`,
and summarise it in the *Extensions used* section of `DELIVERY.md`. Fill in
*Effect* at the end of the build, and say so plainly when an extension did
not help.
