---
name: bench-qa-scorecard
description: Exact format of the agentic_bench QA scorecard.json and QA_REPORT.md, how to score the four QA categories (correctness, robustness, performance, design) from evidence, issue severities, a complete example and a validator script. Use when writing or fixing the scorecard.
---

# Scorecard

Write `scorecard.json` in your WORKSPACE. Score against the anchors in
`RUBRIC.md`; use the whole 0–10 scale, to one decimal (steps of 0.1). Every
justification names the evidence: a command, a harness test id, a file:line.

```json
{
  "technology": "go",
  "scores": {
    "correctness": {"score": 8, "justification": "62/66 acceptance tests pass; the 4 failures are real: percentiles off by one for n<10 (summary.percentiles_various_sizes), reproduced by hand."},
    "robustness":  {"score": 6, "justification": "Invalid UTF-8 crashes it (stack trace, exit 2, see evidence/utf8.txt); all usage errors are correct."},
    "performance": {"score": 9, "justification": "Shared workload fastest in its class; my 16x scaling test shows linear time and flat memory."},
    "design":      {"score": 7, "justification": "Clean parser/aggregator split (internal/parse, internal/stats); tests cover parsing but not output formats."}
  },
  "issues": [
    {"severity": "major", "category": "robustness", "title": "Crash on invalid UTF-8",
     "evidence": "printf '\\xff\\n' | bash subject/scripts/run.sh summary  -> panic, exit 2"}
  ],
  "summary": "Correct and fast; one crash on invalid UTF-8; well structured."
}
```

Rules:
- `scores` has exactly `correctness`, `robustness`, `performance`, `design`.
  Builder cost is measured, not judged.
- Your scores are reported next to the measurements (acceptance pass rate, shared
  perf metrics), never mixed with them, so judge what the measurements miss: edge
  cases you found, scaling, behaviour the suite doesn't cover. Don't just restate
  the pass rate.
- `issues`: every problem, with `severity` `critical` (wrong results on
  normal input, crashes, security holes, cheating), `major` (a requirement or
  important edge case fails, serious design flaw) or `minor`, and a `category`
  from the four above. An empty list is fine for a flawless build.
- `summary`: two or three sentences.

`QA_REPORT.md`: a short narrative: what you tested, what you found, why the
scores are what they are.

Validate before you finish:

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/validate_scorecard.py" scorecard.json --tech <tech>
```
