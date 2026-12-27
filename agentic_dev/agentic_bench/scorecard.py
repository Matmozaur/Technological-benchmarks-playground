"""QA scorecard format and validation (docs/ARCHITECTURE.md §8).

    {"technology": "go",
     "scores": {"<category>": {"score": 0-10, "justification": "..."}, ...},
     "issues": [{"severity": "critical|major|minor", "category": "<category>",
                 "title": "...", "evidence": "..."}],
     "summary": "..."}

`scores` holds exactly the criteria in rubric.toml (correctness, robustness,
performance, design).
"""
from __future__ import annotations

from typing import Any

SEVERITIES = ("critical", "major", "minor")


def qa_categories(rubric: dict) -> list[str]:
    return [c["id"] for c in rubric["category"]]


def _text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def validate(card: Any, tech: str, rubric: dict) -> list[str]:
    """Return a list of problems; empty means valid."""
    if not isinstance(card, dict):
        return ["the scorecard must be a JSON object"]
    errors = []
    if card.get("technology") != tech:
        errors.append(f'"technology" must be "{tech}"')
    cats = qa_categories(rubric)
    scores = card.get("scores")
    if not isinstance(scores, dict):
        errors.append('"scores" must be an object with the keys ' + ", ".join(cats))
        scores = {}
    for cat in cats:
        entry = scores.get(cat)
        if not isinstance(entry, dict):
            errors.append(f'scores.{cat} is missing (needs "score" and "justification")')
            continue
        s = entry.get("score")
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not 0 <= s <= 10:
            errors.append(f"scores.{cat}.score must be a number from 0 to 10")
        elif abs(s * 10 - round(s * 10)) > 1e-6:
            errors.append(f"scores.{cat}.score must have at most one decimal (steps of 0.1)")
        if not _text(entry.get("justification")):
            errors.append(f"scores.{cat}.justification must be a non-empty string")
    for extra in sorted(set(scores) - set(cats)):
        errors.append(f"scores.{extra} is not a QA category (allowed: {', '.join(cats)})")
    issues = card.get("issues")
    if not isinstance(issues, list):
        errors.append('"issues" must be a list (it may be empty)')
        issues = []
    for i, issue in enumerate(issues):
        if not isinstance(issue, dict):
            errors.append(f"issues[{i}] must be an object")
            continue
        if issue.get("severity") not in SEVERITIES:
            errors.append(f"issues[{i}].severity must be one of {', '.join(SEVERITIES)}")
        if issue.get("category") not in cats:
            errors.append(f"issues[{i}].category must be one of {', '.join(cats)}")
        for key in ("title", "evidence"):
            if not _text(issue.get(key)):
                errors.append(f"issues[{i}].{key} must be a non-empty string")
    if not _text(card.get("summary")):
        errors.append('"summary" must be a non-empty string')
    return errors
