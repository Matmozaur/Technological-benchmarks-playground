---
name: bench-builder-self-extend
description: How a one-shot benchmark builder can extend its own tooling while it runs as a subagent - project skills, language tools and packages, system packages, helper subagents - what works mid-run, what doesn't, and how to log it in EXTENSIONS.md. Use when a missing tool or a repeated procedure is slowing the build down.
---

# Extending your own tooling

Optional, and it costs tokens: extend only when it clearly saves more than it
costs. Log every extension in `EXTENSIONS.md` (one line each: what, why, did it
help). The benchmark records what you added.

| Need | Do this | Works mid-run? |
| ---- | ------- | -------------- |
| A multi-step procedure you will repeat (regenerate fixtures, a conformance check) | a project skill: `<WORKSPACE>/.claude/skills/<name>/SKILL.md` with a script next to it; run the script directly or read the SKILL.md when needed | yes |
| A linter, formatter, test runner or library | install it as a project (dev) dependency with the language's package manager | yes |
| A system package (compiler, library) | `sudo apt-get install -y …` inside the image only; also make `scripts/build.sh` work without manual steps | yes (image only) |
| A separable task that benefits from a fresh context (write black-box tests from SPEC.md, review a module) | start a general-purpose helper subagent with the Agent tool, if you have it | if the Agent tool is available |
| An MCP server or a Claude Code plugin | not possible: they load only at session start | no |

A skill file needs YAML front matter with `name` (the directory name) and a
`description` that says what it does and when to use it, then the steps.

Don't extend for one-off commands or "might be useful" ideas.
