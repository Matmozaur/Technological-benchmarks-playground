---
name: bench-results
description: Interpret and compare agentic_bench results - every metric side by side (acceptance tests, clean rebuild, QA scores and issues, builder cost/tokens/tool calls/time, stress-workload performance) plus the weighted QA score, quality versus cost and time, QA findings (in each qa/<tech>/), and comparisons across runs. Uses the bench-results MCP server when available, otherwise reads runs/<id>/ files. Use when the user asks how technologies compare, where each is strong or weak, at what cost, or how runs differ.
argument-hint: "[run_id ...]"
---

# Reading the results (free, read-only)

Request: `$ARGUMENTS`. Without a run id, list the runs and take the latest one
with a report. Never edit `agentic_dev/runs/` (a hook blocks it); to regenerate the
report run `cd agentic_dev && python3 -m agentic_bench finalize <id>`.

Each metric is compared on its own. The only composite is the **QA score**
(`qa_score`): the weighted mean of the evaluator's correctness, robustness (minus a lag penalty for a build that serves unacceptably slowly) and design scores and the issues score; performance is reported in its own section, summarized by a 0–10 performance score that is not part of the QA score; weights in
`agentic_dev/rubric/rubric.toml`. There is no overall ranking: never add metrics
up into a winner; describe trade-offs instead.

## Data

MCP server `bench-results`, if available: `agentic_list_runs`, `agentic_results`
(all metrics, optionally one `group`), `agentic_scorecard`, `agentic_run_status`,
`agentic_compare_runs` (one `metric` across runs), `agentic_rubric`.
Otherwise read (from `agentic_dev/`):

```
runs/<id>/results.json                 metrics[]: id, name, group, unit, better, values{tech}, best[], ratio{tech}, detail{tech}
runs/<id>/report.html                  the report with charts (open in a browser); report.md + charts/*.svg are the same
runs/<id>/builds/<tech>/build.json     build status, delivery problems, usage (tokens, cost), tool calls, time, LOC, extensions
runs/<id>/qa/<tech>/scorecard.json     QA scores with justifications, issues
runs/<id>/qa/<tech>/harness_results/   summary.json, acceptance.json (per test), perf.json
```

Metric groups: Correctness (delivery contract, clean rebuild, own tests, shared
acceptance pass rate), Acceptance tests by tag, QA evaluation (weighted QA score, four
0–10 scores, issue counts by severity), Builder agent (cost, tokens, tool calls, time, LOC, tooling
added), Performance (every stress-workload metric). `ratio` = how many times worse
than the best, for costs and performance.

## What to report

1. **Headline table**: per technology the acceptance pass rate, clean rebuild, QA
   score and the four QA scores, critical/major issues, cost, time and the main perf metric. Mark the best
   per metric; no totals.
2. **Strengths and weaknesses** per technology: where it is best, where it is far
   behind (ratio ≥ 2, or a pass-rate gap of more than about 10 points).
3. **Quality against cost and time**: which builds reach a high pass rate and QA
   score at low cost and in little time, and which spent the most for what.
4. **Findings**: critical and major issues, failing test tags, a failed clean
   rebuild, tooling the builders added. Where a QA score and the matching
   measurement disagree sharply, say so.
5. **Caveats**: one run is one sample; small differences are noise unless repeated
   runs agree; mention warnings and missing metrics. Point to `report.html`.

Across runs: compare the same spec only, metric by metric, and prefer runs graded
by the same QA model. For repeats of one run (`series` in `run.json`), run
`cd agentic_dev && python3 -m agentic_bench spread <series>` (free) and report medians, ranges and
which technologies are not separated from the best. Don't compare performance between runs with
different `harness_sha256` in `results.json`.
