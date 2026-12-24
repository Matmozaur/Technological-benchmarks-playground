---
name: analyze-results
description: Interpret and compare agentic_bench results - rankings, per-category 0-10 scores, what drives the ranking under each weight profile (agentic_fit, production_quality, cost_sensitive, performance_critical), cost/quality trade-offs, QA scorecards and issues, calibration, and comparisons across several runs (same spec, different builder or QA models). Uses the bench-results MCP server when available, otherwise reads runs/<id>/ files. Use when the user asks which technology won, why, at what cost, or how runs differ.
argument-hint: "[run_id ...] [--profile NAME]"
---

# Analyze and compare results

Reading results is free and read-only. Never edit anything under
`agentic_dev/runs/`, because a hook blocks it. To change scores, change the
rubric and re-score.

Request: `$ARGUMENTS` (no run id means: list the runs, then pick the latest
finished one or ask)

## 1. Get the data

**Preferred:** the project MCP server `bench-results`. Use its tools if they
are available:

| Tool | Use |
| ---- | --- |
| `mcp__bench-results__agentic_list_runs` | runs, newest first: spec, techs, models, statuses, ranking |
| `mcp__bench-results__agentic_run_status` | one run: build status, delivery problems, cost, turns, tokens, extensions, QA status |
| `mcp__bench-results__agentic_scores` | leaderboard + category matrix (`profile` optional) |
| `mcp__bench-results__agentic_scorecard` | one tech's QA scorecard: verdict, issues by severity, category justifications, probe |
| `mcp__bench-results__agentic_compare_runs` | overall score + builder cost per tech across runs |
| `mcp__bench-results__agentic_rubric` | categories, sources and weights per profile |

**Fallback:** read the files directly (from `agentic_dev/`):

```
runs/<id>/run.json                       spec, techs, builder/QA model, statuses
runs/<id>/scores.json                    final scores (scores.preliminary.json = before calibration)
runs/<id>/report/report.md               rendered report with charts
runs/<id>/builds/<tech>/build.json       status, delivery_problems, totals (cost, tokens, turns, wall clock), artifacts, extensions
runs/<id>/qa/<tech>/scorecard.json       QA scores + justifications, requirements, issues, probe
runs/<id>/qa/<tech>/QA_REPORT.md         QA narrative
runs/<id>/qa/<tech>/harness_results/     summary.json, acceptance.json, perf.json
runs/<id>/qa/calibration/calibration.json  adjustments, harness exclusions, commentary
rubric/rubric.toml                       categories, weights, objective parameters
```

If the scorecards exist but `scores.json` is missing or stale, recompute
for free with `python3 -m agentic_bench score <id> && python3 -m agentic_bench report <id>`.

**Drivers:** a deterministic decomposition of the ranking, covering every
profile, category swing, the gap between #1 and #2, objective vs QA
disagreements and points per dollar:

```bash
cd agentic_dev && python3 "${CLAUDE_SKILL_DIR}/scripts/drivers.py" <run_id> [--profile cost_sensitive] [--json]
```

## 2. How to read the scores

- **Overall** = Σ wᶜ·sᶜ / Σ wᶜ over non-null categories. The ranking uses
  `default_profile` (`agentic_fit`). Always show the other profiles too, and
  call out **rank flips**, which are where the user's priorities decide the
  winner.
- **Category sources**:
  - `objective`: `token_cost`, `agent_efficiency`.
  - `qa`: robustness, code quality, architecture, extensibility, test quality, security.
  - `blend`: `requirements_completeness` (0.5), `functional_correctness`
    (0.6), `performance` (0.6), `resource_efficiency` (0.5), `operability`
    (0.4). Each category has `objective`, `qa` and `calibration_delta`
    fields. Large objective vs QA gaps deserve a sentence: either a harness
    test is wrong, or the QA judgement is off.
- **Relative metrics** (`token_cost`, `performance`, `resource_efficiency`,
  `agent_efficiency`) are relative **within one run**: the best scores 10
  and each doubling costs 2.5 points. Across runs with different technology
  sets, compare the raw values instead: `total_cost_usd`, wall clock, turns
  and the perf metrics.
- **Failed builds** get `operability` = 0, `functional_correctness`
  objective = 0, and `agent_efficiency` capped at 4. Check
  `delivery_problems`: a missing script is a different story from a broken
  program.
- **Null categories** are excluded and the weights renormalised. Say so,
  because a technology can look better simply because a category is missing.
- **Calibration**: check `calibrated`, the deltas (each at most ±2), the
  harness exclusions and the `warnings` in `scores.json`.
- **Confidence**: the scorecard `confidence: low` and thin `evidence` both
  weaken a category score. Quote the justification for any surprising score.

## 3. What to report

1. **Leaderboard**: technology, overall under each profile (default first)
   with ranks, builder cost (USD), and build status.
2. **Why**: the top 3–5 driver categories, with scores per technology, and
   what the gap between #1 and #2 is made of.
3. **Cost vs quality**: overall points per USD, and the Pareto set (no other
   technology is both cheaper and better). Name the cheapest acceptable
   option.
4. **Notable findings**: critical and major issues from the scorecards,
   extensibility-probe outcomes (difficulty), requirement gaps (MUSTs that
   fail), and self-extensions the builders added (`build.json.extensions`).
5. **Caveats**: n=1 per technology, since one-shot builds are stochastic.
   Treat overall differences below about 0.5–1.0 as noise unless repeated
   runs agree. Also mention uncalibrated scores, null categories and warnings.

## 4. Comparing runs

Use `agentic_compare_runs` (or `drivers.py` per run) when the runs share
the spec:

- **Different builder models, same QA model**: which technologies gain most
  from the stronger model, and is the extra cost worth it?
- **Different QA models**: compare strictness per category. Prefer
  comparisons made with one QA model.
- **Repeated identical runs**: estimate variance (mean ± spread per
  technology) before concluding.

Do not compare overall scores across **different specs** as if they were
the same scale. Compare rankings instead.

Suggest re-runs (`/agentic-bench:run-benchmark`, `/agentic-bench:run-qa`)
only when they would answer an open question, and mention their cost.
