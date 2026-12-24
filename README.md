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
development**:

1. You provide a requirements spec and a list of technologies.
2. An agentic workflow (Claude Code, headless) develops the software in every technology
   completely separately and automatically, in one shot. Each builder may extend its own tooling
   with skills, subagents, MCP servers and plugins.
3. A separate QA workflow, usually run with a different model, inspects every result. It runs a
   shared black-box acceptance suite, tests invalid input, weird behaviour and stress, reviews the
   design, and tries a change request. It rates each build 0–10 in 13 categories: requirements
   completeness, correctness, robustness, performance, resource efficiency, code quality,
   architecture, extensibility, tests, security, operability, token cost and agent efficiency.
   The categories are combined into weighted overall scores.

See [agentic_dev/README.md](agentic_dev/README.md).

### old

Legacy REST API framework comparison (wrk-based); kept for reference.

## Working on this repo with Claude Code

The repo is set up for [Claude Code](https://code.claude.com): [CLAUDE.md](CLAUDE.md) holds the
project guidance. Project skills, a fairness-review agent and a results-protection hook live in
[.claude/](.claude/). The `bench-results` MCP server is registered in [.mcp.json](.mcp.json).
The in-repo plugin marketplace ([.claude-plugin/marketplace.json](.claude-plugin/marketplace.json))
provides the `agentic-bench` operator plugin plus the toolkits loaded into the benchmark agents.
