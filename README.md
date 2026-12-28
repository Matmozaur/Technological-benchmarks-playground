# Technological-benchmarks-playground
Project dedicated to comparing against each other the technologies we may use for a given task.

Each directory in the project corresponds to a family of technologies we want to benchmark.
For a diagram overview of the whole repo, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### [core_language](core_language/)

Cross-language performance comparison of **C, C++, Rust, Mojo, Go, Java and Python** on a set
of core compute tasks (tight loops, matmul, concurrency, strings). Every language implements the
same algorithms behind an identical CLI, and `hyperfine` measures wall-clock time inside a
resource-limited container. See [core_language/README.md](core_language/README.md).

### [agentic_dev](agentic_dev/)

Benchmarks technologies (programming languages, for a start) for their **fit for agentic
development**, as a Claude Code workflow run from this repository:

1. `/bench-run <spec> <technologies> model=<m>`: you give a requirements spec and the
   technologies to compare. Claude Code starts one isolated builder subagent per technology,
   in parallel. Each develops the software alone, automatically and in one shot, and may
   extend its own tooling with skills, packages and helper subagents.
2. `/bench-qa <run_id> model=<m>`: a separate QA workflow, usually on a different model.
   It rebuilds every result from a clean copy and runs the spec's shared acceptance suite and
   stress workload on it. Then one evaluator per technology tests invalid input, weird
   behaviour and stress, reviews the design and scores it 0–10 on four criteria. The result is
   a report with charts that puts every metric side by side: acceptance pass rate, clean
   rebuild, QA scores and issues, builder cost, tokens, tool calls and time, and the stress-workload
   performance, plus a weighted QA score (weights in `agentic_dev/rubric/rubric.toml`), with
   quality plotted against cost and time. There is no overall ranking.

`/bench-full <spec> <technologies>` does both in one go and then explains the report.

See [agentic_dev/README.md](agentic_dev/README.md). An HTML overview and user manual can be
generated locally as `MANUAL.html` (gitignored).

### [website](website/)

The public site with the agentic_dev results: a short summary, one dashboard per task (repeated runs combined by median) and the run reports:
<https://matmozaur.github.io/Technological-benchmarks-playground/>. It shows only the runs copied
into `website/published/`. See [website/README.md](website/README.md).

### old

Legacy REST API framework comparison (wrk-based); kept for reference.

## Working on this repo with Claude Code

The repo is set up for [Claude Code](https://code.claude.com): [CLAUDE.md](CLAUDE.md) holds the
project guidance. Project skills, a fairness-review agent and a results-protection hook live in
[.claude/](.claude/). The `bench-results` MCP server is registered in [.mcp.json](.mcp.json).
The agentic_dev workflow (`/bench-run`, `/bench-qa`, `/bench-full`), its subagents and their toolkits are
project skills and agents in [.claude/](.claude/) as well.
