"""Scorecard and calibration validation (docs/ARCHITECTURE.md §7.4, §8).

`validate()` returns human-readable error strings (empty list = valid). The
messages are fed back verbatim to the QA agent in the repair loop, so each one
names the JSON path, what is wrong and what is allowed.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

SCHEMA_VERSION = "1.0"

REQUIREMENT_STATUSES = ("pass", "partial", "fail", "not_implemented", "untestable")
TEST_KINDS = (
    "functional", "edge_case", "invalid_input", "robustness", "stress", "performance",
    "concurrency", "security", "fuzz", "extensibility_probe", "review",
)
TEST_RESULTS = ("pass", "fail", "warn", "info")
SEVERITIES = ("critical", "major", "minor", "info")
DIFFICULTIES = ("trivial", "easy", "moderate", "hard", "failed", "not_attempted")
CONFIDENCES = ("low", "medium", "high")

REQUIRED_TOP_LEVEL = (
    "schema_version", "technology", "summary", "requirements", "tests_performed",
    "issues", "extensibility_probe", "scores", "strengths", "weaknesses",
)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _nonempty_str(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _allowed(values: Iterable[str]) -> str:
    return " | ".join(values)


def validate(
    card: object,
    requirement_ids: list[str],
    qa_category_ids: list[str],
    *,
    all_category_ids: Iterable[str] | None = None,
    technology: str | None = None,
) -> list[str]:
    """Validate a scorecard against §8.

    `qa_category_ids` are the categories that must be scored (source qa/blend).
    `issues[].category` may be any id in `all_category_ids` (defaults to the QA
    categories). When `technology` is given, `card.technology` must equal it.
    """
    errors: list[str] = []
    if not isinstance(card, dict):
        return [f"scorecard must be a JSON object, got {type(card).__name__}"]

    qa_ids = list(qa_category_ids)
    issue_cats = set(all_category_ids) if all_category_ids is not None else set(qa_ids)
    issue_cats |= set(qa_ids)

    for key in REQUIRED_TOP_LEVEL:
        if key not in card:
            errors.append(f"missing required top-level key `{key}`")

    if "schema_version" in card and card["schema_version"] != SCHEMA_VERSION:
        errors.append(f'schema_version: must be the string "{SCHEMA_VERSION}", '
                      f"got {card['schema_version']!r}")

    if "technology" in card:
        tech = card["technology"]
        if not _nonempty_str(tech):
            errors.append("technology: must be a non-empty string (the technology id)")
        elif technology is not None and tech != technology:
            errors.append(f"technology: must be {technology!r}, got {tech!r}")

    if "summary" in card and not _nonempty_str(card["summary"]):
        errors.append("summary: must be a non-empty string (2-5 sentence verdict)")

    errors += _validate_requirements(card.get("requirements"), requirement_ids) \
        if "requirements" in card else []
    errors += _validate_tests(card["tests_performed"]) if "tests_performed" in card else []
    errors += _validate_issues(card["issues"], issue_cats) if "issues" in card else []
    if "harness_disputes" in card:
        errors += _validate_disputes(card["harness_disputes"])
    if "extensibility_probe" in card:
        errors += _validate_probe(card["extensibility_probe"])
    if "scores" in card:
        errors += _validate_scores(card["scores"], qa_ids)
    for key in ("strengths", "weaknesses"):
        if key in card:
            val = card[key]
            if not isinstance(val, list):
                errors.append(f"{key}: must be a list of strings")
            else:
                for i, item in enumerate(val):
                    if not isinstance(item, str):
                        errors.append(f"{key}[{i}]: must be a string")
    return errors


def _validate_requirements(reqs: Any, requirement_ids: list[str]) -> list[str]:
    errors: list[str] = []
    if not isinstance(reqs, list):
        return ["requirements: must be a list of {id, status, evidence} objects"]
    known = set(requirement_ids)
    seen: dict[str, int] = {}
    for i, r in enumerate(reqs):
        where = f"requirements[{i}]"
        if not isinstance(r, dict):
            errors.append(f"{where}: must be an object with id, status, evidence")
            continue
        rid = r.get("id")
        if not _nonempty_str(rid):
            errors.append(f"{where}.id: must be a requirement id string")
        else:
            where = f"requirements[{i}] ({rid})"
            if rid not in known:
                errors.append(f"{where}: unknown requirement id {rid!r}; valid ids: "
                              f"{', '.join(requirement_ids)}")
            seen[rid] = seen.get(rid, 0) + 1
        if r.get("status") not in REQUIREMENT_STATUSES:
            errors.append(f"{where}.status: must be one of {_allowed(REQUIREMENT_STATUSES)}, "
                          f"got {r.get('status')!r}")
        if "evidence" in r and not isinstance(r["evidence"], str):
            errors.append(f"{where}.evidence: must be a string")
    for rid, n in seen.items():
        if n > 1 and rid in known:
            errors.append(f"requirements: {rid} appears {n} times; every requirement id must "
                          "appear exactly once")
    missing = [rid for rid in requirement_ids if rid not in seen]
    if missing:
        errors.append(f"requirements: missing requirement ids {', '.join(missing)} "
                      "(every requirement of SPEC.md must appear exactly once)")
    return errors


def _validate_tests(tests: Any) -> list[str]:
    if not isinstance(tests, list):
        return ["tests_performed: must be a list of {name, kind, result, details} objects"]
    errors: list[str] = []
    for i, t in enumerate(tests):
        where = f"tests_performed[{i}]"
        if not isinstance(t, dict):
            errors.append(f"{where}: must be an object")
            continue
        if not _nonempty_str(t.get("name")):
            errors.append(f"{where}.name: must be a non-empty string")
        if t.get("kind") not in TEST_KINDS:
            errors.append(f"{where}.kind: must be one of {_allowed(TEST_KINDS)}, got {t.get('kind')!r}")
        if t.get("result") not in TEST_RESULTS:
            errors.append(f"{where}.result: must be one of {_allowed(TEST_RESULTS)}, "
                          f"got {t.get('result')!r}")
        if "details" in t and not isinstance(t["details"], str):
            errors.append(f"{where}.details: must be a string")
    return errors


def _validate_issues(issues: Any, categories: set[str]) -> list[str]:
    if not isinstance(issues, list):
        return ["issues: must be a list of {severity, category, title, details, evidence} objects"]
    errors: list[str] = []
    for i, it in enumerate(issues):
        where = f"issues[{i}]"
        if not isinstance(it, dict):
            errors.append(f"{where}: must be an object")
            continue
        if it.get("severity") not in SEVERITIES:
            errors.append(f"{where}.severity: must be one of {_allowed(SEVERITIES)}, "
                          f"got {it.get('severity')!r}")
        if it.get("category") not in categories:
            errors.append(f"{where}.category: must be a category id ({_allowed(sorted(categories))}), "
                          f"got {it.get('category')!r}")
        if not _nonempty_str(it.get("title")):
            errors.append(f"{where}.title: must be a non-empty string")
        for key in ("details", "evidence"):
            if key in it and not isinstance(it[key], str):
                errors.append(f"{where}.{key}: must be a string")
    return errors


def _validate_disputes(disputes: Any) -> list[str]:
    if not isinstance(disputes, list):
        return ["harness_disputes: must be a list of {test_id, reason} objects"]
    errors: list[str] = []
    for i, d in enumerate(disputes):
        where = f"harness_disputes[{i}]"
        if not isinstance(d, dict):
            errors.append(f"{where}: must be an object with test_id and reason")
            continue
        if not _nonempty_str(d.get("test_id")):
            errors.append(f"{where}.test_id: must be a non-empty string (an acceptance test id)")
        if not _nonempty_str(d.get("reason")):
            errors.append(f"{where}.reason: must be a non-empty string")
    return errors


def _validate_probe(probe: Any) -> list[str]:
    if not isinstance(probe, dict):
        return ["extensibility_probe: must be an object {attempted, succeeded, summary, difficulty}"]
    errors: list[str] = []
    attempted, succeeded = probe.get("attempted"), probe.get("succeeded")
    difficulty = probe.get("difficulty")
    if not isinstance(attempted, bool):
        errors.append("extensibility_probe.attempted: must be true or false")
    if not isinstance(succeeded, bool):
        errors.append("extensibility_probe.succeeded: must be true or false")
    if not isinstance(probe.get("summary"), str):
        errors.append("extensibility_probe.summary: must be a string")
    if difficulty not in DIFFICULTIES:
        errors.append(f"extensibility_probe.difficulty: must be one of {_allowed(DIFFICULTIES)}, "
                      f"got {difficulty!r}")
    if attempted is False and difficulty in DIFFICULTIES and difficulty != "not_attempted":
        errors.append('extensibility_probe: attempted is false, so difficulty must be "not_attempted"')
    if attempted is True and difficulty == "not_attempted":
        errors.append('extensibility_probe: difficulty "not_attempted" contradicts attempted = true')
    if succeeded is True and attempted is False:
        errors.append("extensibility_probe: succeeded = true requires attempted = true")
    if succeeded is True and difficulty == "failed":
        errors.append('extensibility_probe: difficulty "failed" contradicts succeeded = true')
    return errors


def _validate_scores(scores: Any, qa_ids: list[str]) -> list[str]:
    if not isinstance(scores, dict):
        return ["scores: must be an object keyed by category id"]
    errors: list[str] = []
    missing = [c for c in qa_ids if c not in scores]
    extra = [c for c in scores if c not in qa_ids]
    if missing:
        errors.append(f"scores: missing categories {', '.join(missing)} "
                      f"(must contain exactly: {', '.join(qa_ids)})")
    if extra:
        errors.append(f"scores: unexpected categories {', '.join(map(str, extra))} — only these may be "
                      f"scored: {', '.join(qa_ids)} (other categories are computed objectively)")
    for cat in qa_ids:
        if cat not in scores:
            continue
        entry = scores[cat]
        where = f"scores.{cat}"
        if not isinstance(entry, dict):
            errors.append(f"{where}: must be an object {{score, confidence, justification, evidence}}")
            continue
        s = entry.get("score")
        if not _is_number(s):
            errors.append(f"{where}.score: must be a number 0-10, got {s!r}")
        else:
            if s < 0 or s > 10:
                errors.append(f"{where}.score: must be between 0 and 10, got {s}")
            if abs(s * 10 - round(s * 10)) > 1e-6:
                errors.append(f"{where}.score: at most one decimal place allowed, got {s}")
        if entry.get("confidence") not in CONFIDENCES:
            errors.append(f"{where}.confidence: must be one of {_allowed(CONFIDENCES)}, "
                          f"got {entry.get('confidence')!r}")
        if not _nonempty_str(entry.get("justification")):
            errors.append(f"{where}.justification: must be a non-empty string")
        if "evidence" in entry:
            ev = entry["evidence"]
            if not isinstance(ev, list) or not all(isinstance(x, str) for x in ev):
                errors.append(f"{where}.evidence: must be a list of strings")
    return errors


# ------------------------------------------------------------------ calibration
def sanitize_calibration(
    data: object,
    technologies: Iterable[str],
    qa_category_ids: Iterable[str],
) -> tuple[dict, list[str]]:
    """Return (clean calibration dict, warnings). Invalid entries are dropped.

    Adjustments must name a known technology, a category with a QA component
    and a numeric delta; exclusions need a test_id. Clamping is done in scoring.
    """
    techs, cats = set(technologies), set(qa_category_ids)
    warnings: list[str] = []
    clean: dict = {"schema_version": SCHEMA_VERSION, "adjustments": [],
                   "harness_exclusions": [], "commentary": ""}
    if not isinstance(data, dict):
        return clean, ["calibration.json is not a JSON object; ignored"]
    adjustments = data.get("adjustments", [])
    if not isinstance(adjustments, list):
        warnings.append("calibration.adjustments is not a list; ignored")
        adjustments = []
    for i, a in enumerate(adjustments):
        if not isinstance(a, dict):
            warnings.append(f"calibration.adjustments[{i}] is not an object; ignored")
            continue
        tech, cat, delta = a.get("technology"), a.get("category"), a.get("delta")
        if tech not in techs:
            warnings.append(f"calibration.adjustments[{i}]: unknown technology {tech!r}; ignored")
        elif cat not in cats:
            warnings.append(f"calibration.adjustments[{i}]: category {cat!r} has no QA component; ignored")
        elif not _is_number(delta):
            warnings.append(f"calibration.adjustments[{i}]: delta {delta!r} is not a number; ignored")
        else:
            clean["adjustments"].append({"technology": tech, "category": cat, "delta": float(delta),
                                         "reason": str(a.get("reason", ""))})
    exclusions = data.get("harness_exclusions", [])
    if not isinstance(exclusions, list):
        warnings.append("calibration.harness_exclusions is not a list; ignored")
        exclusions = []
    for i, e in enumerate(exclusions):
        if isinstance(e, str) and e.strip():
            e = {"test_id": e, "reason": ""}
        if not isinstance(e, dict) or not _nonempty_str(e.get("test_id")):
            warnings.append(f"calibration.harness_exclusions[{i}] has no test_id; ignored")
            continue
        clean["harness_exclusions"].append({"test_id": e["test_id"], "reason": str(e.get("reason", ""))})
    commentary = data.get("commentary", "")
    clean["commentary"] = commentary if isinstance(commentary, str) else str(commentary)
    return clean, warnings
