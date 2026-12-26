---
name: bench-results
description: Interpret and compare agentic_bench results - ranking, the five category scores, what drives the ranking, cost versus quality, QA issues, and comparisons across runs. Uses the bench-results MCP server when available, otherwise reads runs/<id>/ files. Use when the user asks which technology won, why, at what cost, or how runs differ.
argument-hint: "[run_id ...]"
---

# Reading the results (free, read-only)

Request: `$ARGUMENTS`. Without a run id, list the runs and take the latest
scored one. Never edit `agentic_dev/runs/` (a hook blocks it); to re-score
after a rubric change run `cd agentic_dev && python3 -m agentic_bench finalize <id>`.

## Data

MCP server `bench-results`, if available: `agentic_list_runs`, `agentic_scores`,
`agentic_scorecard`, `agentic_run_status`, `agentic_compare_runs`, `agentic_rubric`.
Otherwise read (from `agentic_dev/`):

```
runs/<id>/scores.json                  ranking; per technology: overall, categories {score, measured, qa}, facts
runs/<id>/report.md                    the same as tables, plus QA summaries
runs/<id>/builds/<tech>/build.json     build status, delivery problems, tokens, tool calls, time, LOC, extensions
runs/<id>/qa/<tech>/scorecard.json     QA scores with justifications, issues
runs/<id>/qa/<tech>/harness_results/   summary.json, acceptance.json (per test), perf.json
```

## How the scores work

Five categories, 0–10, weights in `agentic_dev/rubric/rubric.toml`:
correctness 35 (70% acceptance pass rate, 30% QA), robustness 20 (QA),
performance 15 (70% shared perf metrics relative to the best, 30% QA),
design 15 (QA), agent cost 15 (builder tokens relative to the cheapest working
build; at most 4 for a build that doesn't work). Relative metrics give the best
technology 10 and take 2.5 points per doubling; they only compare within one run.

## What to report

1. **Ranking**: overall and the five categories per technology, plus build
   status and tokens.
2. **Why**: the categories with the biggest spread, and what the gap between
   #1 and #2 is made of. Where measured and QA parts disagree by 3 or more,
   say so: either a test or a judgement is off.
3. **Cost vs quality**: is the cheapest acceptable technology also near the top?
4. **Findings**: critical and major issues, failed acceptance tests, and
   tooling the builders added (`build.json.extensions`).
5. **Caveats**: one run is one sample; differences below about 1 point are
   noise unless repeated runs agree. Mention missing categories and warnings.

Across runs: compare the same spec only; use raw numbers (tokens, acceptance,
perf values) rather than relative scores, and prefer runs graded by the same
QA model.
