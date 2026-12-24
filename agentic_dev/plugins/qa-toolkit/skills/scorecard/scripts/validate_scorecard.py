#!/usr/bin/env python3
"""Validate a QA scorecard.json against docs/ARCHITECTURE.md section 8 (+ consistency checks).

    python3 validate_scorecard.py                      # scorecard.json + SPEC.md in the cwd
    python3 validate_scorecard.py scorecard.json SPEC.md
    python3 validate_scorecard.py scorecard.json SPEC.md --rubric rubric/rubric.toml --json

ERRORS (exit 1) = the orchestrator would reject the scorecard:
  * not a JSON object / missing or mistyped top-level field
  * schema_version != "1.0"; technology / summary empty
  * requirements[]: every requirement id of SPEC.md exactly once, no unknown ids,
    status in pass|partial|fail|not_implemented|untestable, evidence non-empty
  * tests_performed[]: name, kind (functional|edge_case|invalid_input|robustness|stress|performance|
    concurrency|security|fuzz|extensibility_probe|review), result (pass|fail|warn|info), details
  * issues[]: severity (critical|major|minor|info), category = a known category id, title, details
  * harness_disputes[]: test_id + reason
  * extensibility_probe: attempted/succeeded booleans, summary, difficulty
    (trivial|easy|moderate|hard|failed|not_attempted), and they must agree with each other
  * scores: EXACTLY the QA-graded categories (source qa or blend), each with score 0-10 (number,
    at most one decimal), confidence low|medium|high, non-empty justification, evidence list
  * strengths / weaknesses: lists of strings
WARNINGS (exit 0) = probably wrong, fix if you can: unknown top-level keys, empty evidence lists,
  scores that contradict issues (a critical issue but score > 6, ...), evidence paths that do not
  exist, disputes naming tests absent from harness_results/acceptance.json, too few tests_performed.

Category ids come from (first found): --categories a,b,c | --rubric rubric.toml (source qa/blend) |
rubric/scorecard.schema.json next to the scorecard or in the cwd (properties.scores.required) |
the built-in list. Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

REQUIREMENT_RE = re.compile(
    r"^\s*[-*]\s+\*\*(?P<id>[A-Z]{2,4}-\d+(?:\.\d+)?)\*\*\s*"
    r"(?:\((?P<priority>MUST|SHOULD|MAY)\))?\s*[:\u2014\u2013-]?\s*(?P<text>.+)$"
)
BUILTIN_QA_CATEGORIES = ["requirements_completeness", "functional_correctness", "robustness", "performance",
                         "resource_efficiency", "code_quality", "architecture", "extensibility", "test_quality",
                         "security", "operability"]
OBJECTIVE_ONLY = ["token_cost", "agent_efficiency"]
REQ_STATUS = {"pass", "partial", "fail", "not_implemented", "untestable"}
TEST_KINDS = {"functional", "edge_case", "invalid_input", "robustness", "stress", "performance", "concurrency",
              "security", "fuzz", "extensibility_probe", "review"}
TEST_RESULTS = {"pass", "fail", "warn", "info"}
SEVERITIES = {"critical", "major", "minor", "info"}
DIFFICULTIES = {"trivial", "easy", "moderate", "hard", "failed", "not_attempted"}
CONFIDENCE = {"low", "medium", "high"}
TOP_LEVEL = {"schema_version": str, "technology": str, "summary": str, "requirements": list, "tests_performed": list,
             "issues": list, "harness_disputes": list, "extensibility_probe": dict, "scores": dict,
             "strengths": list, "weaknesses": list}
SEVERITY_CAP = {"critical": 6.0, "major": 8.5}  # warn when a category with such an issue scores above this


def parse_requirements(markdown: str) -> list[tuple[str, str]]:
    seen, out, in_code = set(), [], False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = REQUIREMENT_RE.match(line)
        if m and m.group("id") not in seen:
            seen.add(m.group("id"))
            out.append((m.group("id"), m.group("priority") or "MUST"))
    return out


def load_categories(args, scorecard_path: str) -> tuple[list[str], str]:
    if args.categories:
        return [c.strip() for c in args.categories.split(",") if c.strip()], "--categories"
    if args.rubric:
        import tomllib
        with open(args.rubric, "rb") as f:
            data = tomllib.load(f)
        cats = [c["id"] for c in data.get("category", []) if c.get("source") in ("qa", "blend")]
        return cats, args.rubric
    for base in (os.path.dirname(os.path.abspath(scorecard_path)), os.getcwd()):
        p = os.path.join(base, "rubric", "scorecard.schema.json")
        if os.path.exists(p):
            try:
                schema = json.load(open(p, encoding="utf-8"))
                req = schema.get("properties", {}).get("scores", {}).get("required")
                if isinstance(req, list) and req and all(isinstance(x, str) and re.fullmatch(r"[a-z_]+", x) for x in req):
                    return req, p
            except (OSError, ValueError, AttributeError):
                pass
    return BUILTIN_QA_CATEGORIES, "built-in"


def nonempty_str(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def validate(card, spec_ids: list[tuple[str, str]] | None, categories: list[str], base_dir: str,
             acceptance_ids: set[str] | None) -> tuple[list[str], list[str]]:
    E: list[str] = []
    W: list[str] = []
    if not isinstance(card, dict):
        return ["scorecard is not a JSON object"], W
    for key, typ in TOP_LEVEL.items():
        if key not in card:
            E.append(f"missing top-level field '{key}'")
        elif not isinstance(card[key], typ):
            E.append(f"'{key}' must be a {typ.__name__}, got {type(card[key]).__name__}")
    for key in card:
        if key not in TOP_LEVEL:
            W.append(f"unknown top-level field '{key}' (ignored by the orchestrator?)")
    if card.get("schema_version") != "1.0":
        E.append(f"schema_version must be \"1.0\", got {card.get('schema_version')!r}")
    for key in ("technology", "summary"):
        if key in card and not nonempty_str(card[key]):
            E.append(f"'{key}' must be a non-empty string")
    tech_env = os.environ.get("AGENTIC_BENCH_TECH")
    if tech_env and isinstance(card.get("technology"), str) and card["technology"] != tech_env:
        W.append(f"technology {card['technology']!r} differs from AGENTIC_BENCH_TECH={tech_env!r}")

    all_cats = set(categories) | set(OBJECTIVE_ONLY)
    req_status: dict[str, str] = {}
    # requirements
    if isinstance(card.get("requirements"), list):
        counts: dict[str, int] = {}
        for i, r in enumerate(card["requirements"]):
            where = f"requirements[{i}]"
            if not isinstance(r, dict):
                E.append(f"{where} must be an object")
                continue
            rid = r.get("id")
            if not nonempty_str(rid):
                E.append(f"{where}.id missing")
                continue
            counts[rid] = counts.get(rid, 0) + 1
            if r.get("status") not in REQ_STATUS:
                E.append(f"{where} ({rid}).status {r.get('status')!r} not in {sorted(REQ_STATUS)}")
            else:
                req_status[rid] = r["status"]
            if not nonempty_str(r.get("evidence")):
                E.append(f"{where} ({rid}).evidence must be a non-empty string (harness test ids, evidence/ files, ...)")
        for rid, n in counts.items():
            if n > 1:
                E.append(f"requirement {rid} appears {n} times (must be exactly once)")
        if spec_ids is not None:
            ids = [i for i, _ in spec_ids]
            for rid in ids:
                if rid not in counts:
                    E.append(f"requirement {rid} from SPEC.md is missing in requirements[]")
            for rid in counts:
                if rid not in ids:
                    E.append(f"requirement {rid} is not a requirement id of SPEC.md")
            prio = dict(spec_ids)
            n_must_bad = sum(1 for rid, s in req_status.items() if prio.get(rid) == "MUST" and s in ("fail", "not_implemented"))
            rc = card.get("scores", {}).get("requirements_completeness", {}) if isinstance(card.get("scores"), dict) else {}
            if isinstance(rc, dict) and isinstance(rc.get("score"), (int, float)) and n_must_bad and rc["score"] >= 9.5:
                W.append(f"requirements_completeness scores {rc['score']} although {n_must_bad} MUST requirement(s) fail")
            if ids and all(req_status.get(i) == "untestable" for i in ids):
                W.append("every requirement is 'untestable' - use fail/not_implemented when the build does not work")
    # tests_performed
    tp = card.get("tests_performed") if isinstance(card.get("tests_performed"), list) else []
    for i, t in enumerate(tp):
        where = f"tests_performed[{i}]"
        if not isinstance(t, dict):
            E.append(f"{where} must be an object")
            continue
        if not nonempty_str(t.get("name")):
            E.append(f"{where}.name must be a non-empty string")
        if t.get("kind") not in TEST_KINDS:
            E.append(f"{where}.kind {t.get('kind')!r} not in {sorted(TEST_KINDS)}")
        if t.get("result") not in TEST_RESULTS:
            E.append(f"{where}.result {t.get('result')!r} not in {sorted(TEST_RESULTS)}")
        if not isinstance(t.get("details"), str):
            E.append(f"{where}.details must be a string")
        elif not t["details"].strip():
            W.append(f"{where}.details is empty - say what was run and what happened")
    if isinstance(card.get("tests_performed"), list):
        kinds = {t.get("kind") for t in tp if isinstance(t, dict)}
        if len(tp) < 10:
            W.append(f"only {len(tp)} tests_performed - exploratory QA normally records 15+")
        for k in ("invalid_input", "robustness", "review"):
            if k not in kinds:
                W.append(f"no tests_performed of kind '{k}'")
    # issues
    issues = card.get("issues") if isinstance(card.get("issues"), list) else []
    worst: dict[str, str] = {}
    rank = {"critical": 3, "major": 2, "minor": 1, "info": 0}
    for i, it in enumerate(issues):
        where = f"issues[{i}]"
        if not isinstance(it, dict):
            E.append(f"{where} must be an object")
            continue
        if it.get("severity") not in SEVERITIES:
            E.append(f"{where}.severity {it.get('severity')!r} not in {sorted(SEVERITIES)}")
        if it.get("category") not in all_cats:
            E.append(f"{where}.category {it.get('category')!r} is not a category id ({', '.join(categories)})")
        elif it.get("category") in OBJECTIVE_ONLY:
            W.append(f"{where}.category {it['category']!r} is objective-only (measured by the orchestrator)")
        for f in ("title", "details"):
            if not nonempty_str(it.get(f)):
                E.append(f"{where}.{f} must be a non-empty string")
        if "evidence" in it and not isinstance(it["evidence"], str):
            E.append(f"{where}.evidence must be a string")
        elif not nonempty_str(it.get("evidence")) and it.get("severity") in ("critical", "major"):
            W.append(f"{where} ({it.get('severity')}) has no evidence - give a reproduction or an evidence/ file")
        sev, cat = it.get("severity"), it.get("category")
        if sev in rank and cat:
            if cat not in worst or rank[sev] > rank[worst[cat]]:
                worst[cat] = sev
    # harness_disputes
    for i, d in enumerate(card.get("harness_disputes") if isinstance(card.get("harness_disputes"), list) else []):
        where = f"harness_disputes[{i}]"
        if not isinstance(d, dict) or not nonempty_str(d.get("test_id")) or not nonempty_str(d.get("reason")):
            E.append(f"{where} needs non-empty 'test_id' and 'reason'")
        elif acceptance_ids is not None and d["test_id"] not in acceptance_ids:
            W.append(f"{where}.test_id {d['test_id']!r} is not in harness_results/acceptance.json")
    # extensibility_probe
    ep = card.get("extensibility_probe")
    if isinstance(ep, dict):
        for f in ("attempted", "succeeded"):
            if not isinstance(ep.get(f), bool):
                E.append(f"extensibility_probe.{f} must be true/false")
        if not isinstance(ep.get("summary"), str):
            E.append("extensibility_probe.summary must be a string")
        diff = ep.get("difficulty")
        if diff not in DIFFICULTIES:
            E.append(f"extensibility_probe.difficulty {diff!r} not in {sorted(DIFFICULTIES)}")
        if ep.get("attempted") is False and (diff != "not_attempted" or ep.get("succeeded")):
            E.append("extensibility_probe: attempted=false requires difficulty 'not_attempted' and succeeded=false")
        if ep.get("attempted") is True and diff == "not_attempted":
            E.append("extensibility_probe: attempted=true but difficulty 'not_attempted'")
        if ep.get("succeeded") is True and diff in ("failed", "not_attempted"):
            E.append(f"extensibility_probe: succeeded=true contradicts difficulty {diff!r}")
        if ep.get("succeeded") is False and ep.get("attempted") is True and diff in ("trivial", "easy", "moderate", "hard"):
            E.append(f"extensibility_probe: attempted but not succeeded -> difficulty must be 'failed', not {diff!r}")
    # scores
    sc = card.get("scores")
    if isinstance(sc, dict):
        for c in categories:
            if c not in sc:
                E.append(f"scores.{c} missing")
        for c in sc:
            if c not in categories:
                E.append(f"scores.{c} is not a QA-graded category (allowed: {', '.join(categories)})")
        for c, v in sc.items():
            if c not in categories:
                continue
            where = f"scores.{c}"
            if not isinstance(v, dict):
                E.append(f"{where} must be an object with score/confidence/justification/evidence")
                continue
            s = v.get("score")
            if isinstance(s, bool) or not isinstance(s, (int, float)):
                E.append(f"{where}.score must be a number, got {s!r}")
            else:
                if not 0 <= s <= 10:
                    E.append(f"{where}.score {s} out of range 0-10")
                if abs(s * 10 - round(s * 10)) > 1e-6:
                    E.append(f"{where}.score {s} has more than one decimal")
                cap = SEVERITY_CAP.get(worst.get(c, ""))
                if cap is not None and s > cap:
                    W.append(f"{where}.score {s} is high for a category with a {worst[c]} issue (<= {cap} expected)")
            if v.get("confidence") not in CONFIDENCE:
                E.append(f"{where}.confidence {v.get('confidence')!r} not in {sorted(CONFIDENCE)}")
            if not nonempty_str(v.get("justification")):
                E.append(f"{where}.justification must be a non-empty string")
            ev = v.get("evidence")
            if not isinstance(ev, list) or not all(isinstance(x, str) for x in ev):
                E.append(f"{where}.evidence must be a list of strings")
            elif not ev:
                W.append(f"{where}.evidence is empty - cite harness test ids, evidence/ files, file:line")
            else:
                for x in ev:
                    m = re.match(r"((?:evidence|harness_results|probe)/[^\s:,;)]+)", x)
                    if m and not os.path.exists(os.path.join(base_dir, m.group(1))):
                        W.append(f"{where}.evidence references {m.group(1)} which does not exist")
    for key in ("strengths", "weaknesses"):
        v = card.get(key)
        if isinstance(v, list):
            if not all(nonempty_str(x) for x in v):
                E.append(f"{key} must be a list of non-empty strings")
            elif not v:
                W.append(f"{key} is empty")
    for i, it in enumerate(issues):
        if isinstance(it, dict) and isinstance(it.get("evidence"), str):
            m = re.match(r"((?:evidence|harness_results)/\S+)", it["evidence"])
            if m and not os.path.exists(os.path.join(base_dir, m.group(1).rstrip(".,;:)"))):
                W.append(f"issues[{i}].evidence references {m.group(1)} which does not exist")
    return E, W


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scorecard", nargs="?", default="scorecard.json")
    ap.add_argument("spec", nargs="?", default="SPEC.md")
    ap.add_argument("--rubric", help="rubric.toml to read the QA-graded category ids from")
    ap.add_argument("--categories", help="comma-separated category ids (overrides everything)")
    ap.add_argument("--acceptance", help="acceptance.json (default: harness_results/acceptance.json next to the scorecard)")
    ap.add_argument("--json", action="store_true", help="print {errors, warnings} as JSON")
    a = ap.parse_args(argv)
    try:
        with open(a.scorecard, encoding="utf-8") as f:
            card = json.load(f)
    except FileNotFoundError:
        print(f"ERROR: {a.scorecard} not found")
        return 1
    except ValueError as e:
        print(f"ERROR: {a.scorecard} is not valid JSON: {e}")
        return 1
    spec_ids = None
    if os.path.exists(a.spec):
        spec_ids = parse_requirements(open(a.spec, encoding="utf-8").read())
    categories, source = load_categories(a, a.scorecard)
    base = os.path.dirname(os.path.abspath(a.scorecard))
    acc_path = a.acceptance or os.path.join(base, "harness_results", "acceptance.json")
    acceptance_ids = None
    if os.path.exists(acc_path):
        try:
            acceptance_ids = {t.get("id") for t in json.load(open(acc_path)).get("tests", []) if isinstance(t, dict)}
        except (OSError, ValueError, AttributeError):
            pass
    errors, warnings = validate(card, spec_ids, categories, base, acceptance_ids)
    if spec_ids is None:
        warnings.insert(0, f"{a.spec} not found - requirement ids were NOT checked against the spec")
    if a.json:
        print(json.dumps({"errors": errors, "warnings": warnings, "categories_from": source}, indent=2))
    else:
        for e in errors:
            print(f"ERROR: {e}")
        for w in warnings:
            print(f"WARNING: {w}")
        n_req = len(spec_ids) if spec_ids is not None else "?"
        print(f"{'INVALID' if errors else 'OK'}: {len(errors)} error(s), {len(warnings)} warning(s) "
              f"[{n_req} spec requirements, {len(categories)} categories from {source}]")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
