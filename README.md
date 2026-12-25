# Technological-benchmarks-playground
Project dedicated to comparing against each other the technologies we may use for a given task.

Each directory in the project corresponds to a family of technologies we want to benchmark.

### [core_language](core_language/)

Cross-language performance comparison of **C, C++, Rust, Mojo, Go, Java and Python** on a set
of core compute tasks (tight loops, matmul, concurrency, strings). Every language implements the
same algorithms behind an identical CLI, and `hyperfine` measures wall-clock time inside a
resource-limited container. See [core_language/README.md](core_language/README.md).

### [agentic_dev](agentic_dev/)

Benchmarks technologies (programming languages, for a start) for their **fit for agentic
development**, as a Claude Code workflow run from this repository:

1. `/bench-run <spec> <technologies> model=<m>`: you provide a requirements spec and the
   technologies to compare. Claude Code starts one isolated builder subagent per technology,
   in parallel, and each develops the software completely separately and automatically, in one
   shot. Builders may extend their own tooling with skills, packages and helper subagents.
2. `/bench-qa <run_id> model=<m>`: a separate QA workflow, usually with a different model,
   inspects every result. It writes one shared black-box acceptance suite from the spec, runs it
   against a clean rebuild of every build, tests invalid input, weird behaviour and stress,
   reviews the design and tries a change request. It rates each build 0–10 in 13 categories:
   requirements completeness, correctness, robustness, performance, resource efficiency, code
   quality, architecture, extensibility, tests, security, operability, token cost and agent
   efficiency. The categories are combined into weighted overall scores.

See [agentic_dev/README.md](agentic_dev/README.md). An HTML overview and user manual can be
generated locally as `MANUAL.html` (gitignored).

### old

Legacy REST API framework comparison (wrk-based); kept for reference.

## Working on this repo with Claude Code

The repo is set up for [Claude Code](https://code.claude.com): [CLAUDE.md](CLAUDE.md) holds the
project guidance. Project skills, a fairness-review agent and a results-protection hook live in
[.claude/](.claude/). The `bench-results` MCP server is registered in [.mcp.json](.mcp.json).
The agentic_dev workflow (`/bench-run`, `/bench-qa`), its subagents and their toolkits are
project skills and agents in [.claude/](.claude/) as well.
