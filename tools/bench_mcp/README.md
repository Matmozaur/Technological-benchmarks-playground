# bench-results MCP server

A zero-dependency (Python standard library only) [MCP](https://modelcontextprotocol.io)
stdio server that gives Claude Code **read-only** access to the benchmark results
in this repo, so you can ask "which language won matmul?" or "compare the opus and
sonnet runs of the wordfreq spec" without Claude digging through JSON files.

It speaks JSON-RPC 2.0 over newline-delimited stdin/stdout, logs to stderr only,
and never writes anything.

## Tools

| Tool | Arguments | Answers from |
| ---- | --------- | ------------ |
| `list_suites` | — | Every suite (dir with `README.md` + a runner) and what results it has |
| `core_language_results` | `task?` | `core_language/results/summary.json`: per task, languages by mean time with ratio to the fastest (`task: "concurrency"` = small + large) |
| `agentic_list_runs` | — | `agentic_dev/runs/*/run.json`: spec, technologies, builder/QA model, statuses, report path |
| `agentic_run_status` | `run_id` | `run.json` + `builds/<tech>/build.json` (tokens, tool calls, time, LOC, added tooling), delivery problems, clean rebuild, acceptance counts, QA status |
| `agentic_results` | `run_id`, `group?` | `results.json`: every metric per technology, best marked, ratio to the best, incl. the weighted QA score (no overall ranking) |
| `agentic_scorecard` | `run_id`, `technology` | `qa/<tech>/scorecard.json`: summary, QA scores with justifications, issues by severity, acceptance counts |
| `agentic_compare_runs` | `run_ids[]`, `metric?` | One metric (default `acceptance_pass_rate`) per technology side by side across runs |
| `agentic_rubric` | — | `agentic_dev/rubric/rubric.toml`: the four QA criteria and their QA-score weights |

Every result has a Markdown `text` block (tables) plus the full data as
`structuredContent`. Missing or partial files give a clear message instead of a
crash: a run that is still building, a run without scores, or no results at all.
Something a tool cannot answer (unknown run, no scorecard yet) comes back as
`isError: true` with a hint on how to produce it. Malformed arguments, an unknown
tool, or a `run_id`/`technology` that is not a single safe path component (no
`..`, no `/`) get JSON-RPC error `-32602`. Unknown methods get `-32601`.

The data formats are defined in [`agentic_dev/docs/ARCHITECTURE.md`](../../agentic_dev/docs/ARCHITECTURE.md)
(§4 run layout, §8 scorecard, §9.2 results.json) and in
[`core_language/bench/run_benchmarks.py`](../../core_language/bench/run_benchmarks.py) (summary.json).

## Registration

The repo's root `.mcp.json` registers it for everyone who opens the project in
Claude Code. Project servers need a one-time approval; `.claude/settings.json`
pre-approves it with `enabledMcpjsonServers`.

```json
{
  "mcpServers": {
    "bench-results": {
      "command": "python3",
      "args": ["${CLAUDE_PROJECT_DIR:-.}/tools/bench_mcp/server.py"]
    }
  }
}
```

Check it with `/mcp` inside Claude Code, or `claude mcp list`. Tool names appear
as `mcp__bench-results__<tool>`.

## Configuration

| Env var | Default | Meaning |
| ------- | ------- | ------- |
| `BENCH_REPO_ROOT` | parent of `tools/` | Repo to read results from |

The agentic runs directory follows `agentic_dev/config.toml` `[paths] runs_dir`
(default `agentic_dev/runs`). Reading TOML (rubric, config) needs Python 3.11 or
newer for `tomllib`. On older Pythons, `agentic_rubric` reports an error and the
runs directory falls back to the default.

## Manual check

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"list_suites","arguments":{}}}' \
  | python3 tools/bench_mcp/server.py
```

## Tests

```bash
python3 -m unittest tools/bench_mcp/test_server.py -v
```

The tests start the server as a subprocess against a synthetic repo
(`BENCH_REPO_ROOT` set to a temp dir). That repo holds a fake core_language summary,
two scored agentic runs, one partial run, and a traversal target. The tests cover
the protocol (initialize, notifications, ping, errors) and every tool.

## Extending

Add a function `tool_<name>(args) -> (text, data)` and an entry in `TOOLS`
(title, description, `inputSchema`, handler) in `server.py`. Arguments are
checked against `inputSchema` before the handler runs. Raise `ToolError` for
"cannot answer" and `InvalidParams` for bad input. Pass ids that become paths
through `check_id()` and `within()`. Add a test in `test_server.py`.
