"""Deterministic aggregation of build metrics, harness results, QA scorecards and
calibration into `scores.json` (docs/ARCHITECTURE.md §9).

Inputs per technology (all optional except build.json):
  builds/<tech>/build.json, qa/<tech>/harness_results/{summary,acceptance,perf}.json,
  qa/<tech>/scorecard.json; run-level qa/calibration/calibration.json.
"""
from __future__ import annotations

import math
import tomllib
from pathlib import Path
from typing import Any

from . import scorecard as _scorecard
from . import util
from .config import get, resolve_path
from .layout import RunLayout

SCHEMA_VERSION = "1.0"
SOURCES = ("qa", "objective", "blend")

OBJECTIVE_DEFAULTS: dict[str, Any] = {
    "points_per_doubling": 2.5,
    "failed_build_cap": 4.0,
    "calibration_max_delta": 2.0,
    "requirement_priority_weights": {"MUST": 3, "SHOULD": 2, "MAY": 1},
    "requirement_status_values": {"pass": 1.0, "partial": 0.5, "fail": 0.0, "not_implemented": 0.0},
    "token_weights": {"input": 1.0, "output": 5.0, "cache_creation": 1.25, "cache_read": 0.1},
}


# ----------------------------------------------------------------------- rubric
def load_rubric(cfg: dict) -> dict:
    """Parse rubric.toml (path `scoring.rubric`, relative to agentic_dev/)."""
    path = resolve_path(get(cfg, "scoring.rubric", "rubric/rubric.toml"))
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    objective = dict(OBJECTIVE_DEFAULTS)
    for key, value in (raw.get("objective") or {}).items():
        if isinstance(value, dict) and isinstance(objective.get(key), dict):
            objective[key] = {**objective[key], **value}
        else:
            objective[key] = value

    categories: list[dict] = []
    seen: set[str] = set()
    for c in raw.get("category") or raw.get("categories") or []:
        cid = c.get("id")
        source = c.get("source", "qa")
        if not cid or cid in seen:
            raise ValueError(f"{path}: category without id or duplicate id {cid!r}")
        if source not in SOURCES:
            raise ValueError(f"{path}: category {cid}: source must be one of {SOURCES}, got {source!r}")
        seen.add(cid)
        if source == "blend":
            ow = float(c.get("objective_weight", 0.5))
        else:
            ow = 1.0 if source == "objective" else 0.0
        categories.append({
            "id": cid,
            "name": c.get("name", cid),
            "source": source,
            "objective_weight": max(0.0, min(1.0, ow)),
            "summary": c.get("summary", ""),
        })

    profiles: dict[str, dict[str, float]] = {}
    for pname, weights in (raw.get("profiles") or {}).items():
        profiles[pname] = {c["id"]: float((weights or {}).get(c["id"], 0)) for c in categories}
    if not profiles:
        profiles["equal"] = {c["id"]: 1.0 for c in categories}
    default_profile = raw.get("default_profile")
    if default_profile not in profiles:
        default_profile = next(iter(profiles))
    return {
        "version": str(raw.get("version", "")),
        "default_profile": default_profile,
        "objective": objective,
        "categories": categories,
        "profiles": profiles,
        "path": str(path),
    }


def qa_categories(rubric: dict) -> list[dict]:
    """Categories the QA scorecard must score (source `qa` or `blend`)."""
    return [c for c in rubric["categories"] if c["source"] in ("qa", "blend")]


def categories_markdown(rubric: dict, *, qa_only: bool = True) -> str:
    """`- \\`id\\` — **Name**: summary` lines (for the {{CATEGORIES}} placeholder)."""
    cats = qa_categories(rubric) if qa_only else rubric["categories"]
    return "\n".join(f"- `{c['id']}` — **{c['name']}**: {c['summary']}" for c in cats)


# -------------------------------------------------------------- relative score
def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _clamp(x: float, lo: float = 0.0, hi: float = 10.0) -> float:
    return max(lo, min(hi, x))


def relative_score(value, best, ppd, lower_is_better: bool = True) -> float:
    """Best in run = 10; every doubling away from the best costs `ppd` points.

    A missing / non-numeric value (the technology failed to produce the metric)
    scores 0. A value at least as good as `best` scores 10. When the ratio is
    undefined (non-positive numbers) and the value is worse than the best, 0.
    """
    v, b, p = _num(value), _num(best), _num(ppd)
    if v is None:
        return 0.0
    if b is None:
        return 10.0
    p = 2.5 if p is None else p
    if lower_is_better:
        if v <= b:
            return 10.0
        if b <= 0:
            return 0.0
        ratio = v / b
    else:
        if v >= b:
            return 10.0
        if v <= 0:
            return 0.0
        ratio = b / v
    return _clamp(10.0 - p * math.log2(ratio))


def weighted_tokens(totals: dict, weights: dict) -> float:
    """Token-type weighted total; falls back to `total_tokens` (what a Claude Code
    subagent's completion notice reports) when there is no per-type breakdown."""
    t = totals or {}
    if not any(_num(t.get(k)) for k in ("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                        "cache_read_input_tokens")):
        return _num(t.get("total_tokens")) or 0.0
    return (
        (_num(t.get("input_tokens")) or 0) * float(weights.get("input", 1.0))
        + (_num(t.get("output_tokens")) or 0) * float(weights.get("output", 5.0))
        + (_num(t.get("cache_creation_input_tokens")) or 0) * float(weights.get("cache_creation", 1.25))
        + (_num(t.get("cache_read_input_tokens")) or 0) * float(weights.get("cache_read", 0.1))
    )


# ------------------------------------------------------------------ run inputs
def _technologies(run: dict, layout: RunLayout) -> list[str]:
    built = layout.built_technologies()
    ordered = [t.get("id") for t in run.get("technologies", []) if isinstance(t, dict)]
    return [t for t in ordered if t in built] + [t for t in built if t not in ordered]


def _requirements(run: dict, layout: RunLayout) -> list[dict]:
    reqs = (run.get("spec") or {}).get("requirements")
    if isinstance(reqs, list) and reqs:
        return [r for r in reqs if isinstance(r, dict) and r.get("id")]
    try:
        from .spec import load_spec
        return [{"id": r.id, "priority": r.priority, "text": r.text}
                for r in load_spec(layout.spec_dir).requirements]
    except (OSError, ValueError):
        return []


def load_tech_inputs(layout: RunLayout, tech: str) -> dict:
    hr = layout.harness_results(tech)
    return {
        "build": util.read_json(layout.build_json(tech), {}) or {},
        "summary": util.read_json(hr / "summary.json"),
        "acceptance": util.read_json(hr / "acceptance.json"),
        "perf": util.read_json(hr / "perf.json"),
        "scorecard": util.read_json(layout.scorecard(tech)),
    }


def clean_build_ok(summary: dict | None) -> bool | None:
    """True/False from the harness clean build; None when unknown."""
    if not isinstance(summary, dict) or not isinstance(summary.get("build"), dict):
        return None
    b = summary["build"]
    return bool(b.get("ran")) and b.get("exit_code") == 0 and not b.get("timed_out")


def build_failed(summary: dict | None) -> bool:
    """The harness clean build ran and failed / timed out (or could not run)."""
    ok = clean_build_ok(summary)
    return ok is False


def _totals_int(v: Any) -> float:
    if isinstance(v, dict):
        return float(sum(x for x in v.values() if _num(x) is not None))
    return _num(v) or 0.0


# ---------------------------------------------------------- objective metrics
def _obj_requirements(inp: dict, reqs: list[dict], obj: dict) -> tuple[float | None, dict]:
    card = inp["scorecard"]
    if not isinstance(card, dict) or not isinstance(card.get("requirements"), list):
        return None, {"reason": "no scorecard requirement matrix"}
    pw = obj["requirement_priority_weights"]
    sv = obj["requirement_status_values"]
    priority = {r["id"]: r.get("priority") or "MUST" for r in reqs}
    status_by_id: dict[str, str] = {}
    for r in card["requirements"]:
        if isinstance(r, dict) and r.get("id") in priority and r["id"] not in status_by_id:
            status_by_id[r["id"]] = r.get("status")
    num = den = 0.0
    counts: dict[str, int] = {}
    excluded: list[str] = []
    for rid, prio in priority.items():
        status = status_by_id.get(rid, "fail")   # unlisted requirement = not verified
        counts[status] = counts.get(status, 0) + 1
        if status not in sv:
            excluded.append(rid)
            continue
        w = float(pw.get(prio, 1))
        num += w * float(sv[status])
        den += w
    details = {"status_counts": counts, "excluded": excluded,
               "missing_from_scorecard": [r for r in priority if r not in status_by_id]}
    if den <= 0:
        return None, {**details, "reason": "every requirement is untestable"}
    return num / den * 10.0, {**details, "weighted_ratio": round(num / den, 4)}


def _obj_functional(inp: dict, exclusions: set[str]) -> tuple[float | None, dict]:
    summary, acc = inp["summary"], inp["acceptance"]
    if build_failed(summary):
        return 0.0, {"build_failed": True}
    if not isinstance(acc, dict):
        ran = isinstance(summary, dict) and (summary.get("acceptance") or {}).get("ran")
        if ran:
            return 0.0, {"reason": "acceptance ran but produced no acceptance.json"}
        return None, {"reason": "no acceptance results"}
    tests = acc.get("tests")
    applied: list[str] = []
    if isinstance(tests, list) and tests:
        counted = passed = 0
        for t in tests:
            if not isinstance(t, dict):
                continue
            if t.get("id") in exclusions:
                applied.append(t.get("id"))
                continue
            if t.get("status") == "skipped":
                continue
            counted += 1
            passed += t.get("status") == "passed"
    else:
        counted = int((_num(acc.get("total")) or 0) - (_num(acc.get("skipped")) or 0))
        passed = int(_num(acc.get("passed")) or 0)
    details = {"passed": passed, "counted": counted, "excluded_tests": sorted(set(applied))}
    if acc.get("error"):
        details["error"] = acc.get("error")
    if counted <= 0:
        if acc.get("error"):
            return 0.0, details
        return None, {**details, "reason": "no countable acceptance tests"}
    rate = passed / counted
    return rate * 10.0, {**details, "pass_rate": round(rate, 4)}


def _obj_perf(inputs: dict[str, dict], kind: str, ppd: float,
              warnings: list[str]) -> dict[str, tuple[float | None, dict]]:
    """Relative score per metric of `kind`, averaged per technology."""
    names: list[str] = []
    meta: dict[str, dict] = {}
    values: dict[str, dict[str, float | None]] = {t: {} for t in inputs}
    for tech, inp in inputs.items():
        perf = inp["perf"]
        metrics = perf.get("metrics") if isinstance(perf, dict) else None
        for m in metrics if isinstance(metrics, list) else []:
            if not isinstance(m, dict) or m.get("kind") != kind or not m.get("name"):
                continue
            name = m["name"]
            if name not in meta:
                better = m.get("better")
                if better not in ("higher", "lower"):
                    warnings.append(f"{tech}: perf metric {name!r} has no valid 'better' "
                                    f"(higher|lower); assuming lower")
                    better = "lower"
                meta[name] = {"better": better, "unit": m.get("unit", "")}
                names.append(name)
            values[tech][name] = _num(m.get("value"))
    out: dict[str, tuple[float | None, dict]] = {}
    if not names:
        for tech in inputs:
            out[tech] = (None, {"reason": f"no {kind} metrics in any perf.json"})
        return out
    best: dict[str, float | None] = {}
    for name in names:
        valid = [v[name] for v in values.values() if v.get(name) is not None]
        if not valid:
            best[name] = None
        else:
            best[name] = min(valid) if meta[name]["better"] == "lower" else max(valid)
    for tech in inputs:
        per: dict[str, dict] = {}
        scores = []
        for name in names:
            v = values[tech].get(name)
            s = relative_score(v, best[name], ppd, meta[name]["better"] == "lower") \
                if best[name] is not None else 0.0
            scores.append(s)
            per[name] = {"value": v, "unit": meta[name]["unit"], "better": meta[name]["better"],
                         "best": best[name], "score": round(s, 2)}
        out[tech] = (sum(scores) / len(scores), {"metrics": per})
    return out


def _obj_operability(inp: dict) -> tuple[float | None, dict]:
    ok = clean_build_ok(inp["summary"])
    build = inp["build"]
    problems = build.get("delivery_problems") or []
    valid = build.get("delivery_valid")
    if valid is None:
        valid = not problems
    details = {"clean_build_ok": ok, "delivery_valid": bool(valid), "delivery_problems": problems}
    if ok is None:
        return None, {**details, "reason": "no harness clean-build result"}
    if not ok:
        return 0.0, details
    return (10.0 if valid else 5.0), details


def _obj_token_cost(inputs: dict[str, dict], obj: dict, ppd: float,
                    warnings: list[str]) -> dict[str, tuple[float | None, dict]]:
    tw = obj["token_weights"]
    costs = {t: _num((i["build"].get("totals") or {}).get("total_cost_usd")) for t, i in inputs.items()}
    toks = {t: weighted_tokens(i["build"].get("totals") or {}, tw) for t, i in inputs.items()}
    use_cost = all(c is not None and c > 0 for c in costs.values())
    if not use_cost and any(c is not None and c > 0 for c in costs.values()):
        warnings.append("token_cost: total_cost_usd missing for some technologies; "
                        "all technologies compared by weighted tokens instead")
    basis = "total_cost_usd" if use_cost else "weighted_tokens"
    vals = {t: (costs[t] if use_cost else (toks[t] if toks[t] > 0 else None)) for t in inputs}
    valid = [v for v in vals.values() if v is not None]
    best = min(valid) if valid else None
    out = {}
    for tech in inputs:
        details = {"basis": basis, "total_cost_usd": costs[tech],
                   "weighted_tokens": round(toks[tech], 1), "best": best}
        if vals[tech] is None:
            out[tech] = (None, {**details, "reason": "no cost or token data"})
        else:
            out[tech] = (relative_score(vals[tech], best, ppd, True), details)
    return out


def _obj_agent_efficiency(inputs: dict[str, dict], obj: dict,
                          ppd: float) -> dict[str, tuple[float | None, dict]]:
    walls, turns = {}, {}
    for t, i in inputs.items():
        tot = i["build"].get("totals") or {}
        w = _num(tot.get("wall_clock_s"))
        n = _num(tot.get("num_turns")) or _num(tot.get("tool_calls"))   # workflow: tool calls
        walls[t] = w if w and w > 0 else None
        turns[t] = n if n and n > 0 else None
    best_wall = min([v for v in walls.values() if v is not None], default=None)
    best_turns = min([v for v in turns.values() if v is not None], default=None)
    cap = float(obj.get("failed_build_cap", 4.0))
    out = {}
    for tech, inp in inputs.items():
        build = inp["build"]
        tot = build.get("totals") or {}
        results = _totals_int(tot.get("tool_results")) or _totals_int(tot.get("tool_calls"))
        errors = _totals_int(tot.get("tool_errors"))
        rate = min(1.0, errors / results) if results > 0 else None
        comps = {
            "wall_clock": relative_score(walls[tech], best_wall, ppd) if walls[tech] else None,
            "turns": relative_score(turns[tech], best_turns, ppd) if turns[tech] else None,
            "tool_success": (1.0 - rate) * 10.0 if rate is not None else None,
        }
        present = [v for v in comps.values() if v is not None]
        details = {"wall_clock_s": walls[tech], "num_turns": turns[tech],
                   "tool_error_rate": round(rate, 4) if rate is not None else None,
                   "components": {k: (round(v, 2) if v is not None else None) for k, v in comps.items()},
                   "build_status": build.get("status"), "capped": False}
        if not present:
            out[tech] = (None, {**details, "reason": "no wall clock / turn / tool data"})
            continue
        value = sum(present) / len(present)
        if build.get("status") != "succeeded" and value > cap:
            value = cap
            details["capped"] = True
        out[tech] = (value, details)
    return out


# ----------------------------------------------------------------------- score
def _qa_score(card: Any, cat: str) -> tuple[float | None, dict]:
    if not isinstance(card, dict) or not isinstance(card.get("scores"), dict):
        return None, {}
    entry = card["scores"].get(cat)
    if not isinstance(entry, dict):
        return None, {}
    s = _num(entry.get("score"))
    if s is None:
        return None, {}
    return _clamp(s), {"confidence": entry.get("confidence")}


def _r(x: float | None, nd: int = 2) -> float | None:
    return None if x is None else round(x, nd)


def score_run(cfg: dict, layout: RunLayout, *, calibrated: bool = True) -> dict:
    """Compute per-category and overall scores; write scores.json (calibrated) or
    scores.preliminary.json (uncalibrated) and return the dict (§9.4)."""
    rubric = load_rubric(cfg)
    obj = rubric["objective"]
    ppd = float(obj.get("points_per_doubling", 2.5))
    max_delta = abs(float(obj.get("calibration_max_delta", 2.0)))
    warnings: list[str] = []
    notes: list[str] = []
    run = util.read_json(layout.run_json, {}) or {}
    techs = _technologies(run, layout)
    reqs = _requirements(run, layout)
    req_ids = [r["id"] for r in reqs]
    qa_ids = [c["id"] for c in qa_categories(rubric)]
    all_ids = [c["id"] for c in rubric["categories"]]
    if not techs:
        warnings.append("no technology has a build.json; nothing to score")
    if len(techs) == 1:
        notes.append("single technology: relative scores (performance, resources, token cost, "
                     "efficiency) are 10 by definition")

    inputs = {t: load_tech_inputs(layout, t) for t in techs}
    for tech, inp in inputs.items():
        card = inp["scorecard"]
        if card is None:
            warnings.append(f"{tech}: no scorecard.json — scored on objective data only")
            continue
        errs = _scorecard.validate(card, req_ids, qa_ids, all_category_ids=all_ids)
        if errs:
            warnings.append(f"{tech}: scorecard.json has {len(errs)} validation error(s); "
                            f"using its valid parts (first: {errs[0]})")

    # Calibration.
    calibration: dict | None = None
    if calibrated:
        raw = util.read_json(layout.calibration_json())
        if raw is None:
            if len(techs) > 1:
                warnings.append("no calibration.json — scores are uncalibrated "
                                "(per-technology QA harness_disputes used as exclusions)")
        else:
            calibration, cw = _scorecard.sanitize_calibration(raw, techs, qa_ids)
            warnings += [f"calibration: {w}" for w in cw]
    global_exclusions = {e["test_id"] for e in (calibration or {}).get("harness_exclusions", [])}
    deltas: dict[tuple[str, str], float] = {}
    reasons: dict[tuple[str, str], list[str]] = {}
    for adj in (calibration or {}).get("adjustments", []):
        key = (adj["technology"], adj["category"])
        d = adj["delta"]
        if abs(d) > max_delta:
            warnings.append(f"calibration: {key[0]}/{key[1]} delta {d:+g} clamped to ±{max_delta:g}")
        deltas[key] = deltas.get(key, 0.0) + _clamp(d, -max_delta, max_delta)
        if adj.get("reason"):
            reasons.setdefault(key, []).append(adj["reason"])
    for key, d in list(deltas.items()):
        deltas[key] = _clamp(d, -max_delta, max_delta)

    # Objective components.
    objective: dict[str, dict[str, tuple[float | None, dict]]] = {}
    for c in rubric["categories"]:
        if c["source"] == "qa":
            continue
        cid = c["id"]
        if cid == "requirements_completeness":
            objective[cid] = {t: _obj_requirements(inputs[t], reqs, obj) for t in techs}
        elif cid == "functional_correctness":
            per = {}
            for t in techs:
                if calibration is not None:
                    excl = global_exclusions
                else:
                    card = inputs[t]["scorecard"]
                    disputes = card.get("harness_disputes") if isinstance(card, dict) else None
                    excl = {d.get("test_id") for d in disputes or [] if isinstance(d, dict)}
                per[t] = _obj_functional(inputs[t], excl)
            objective[cid] = per
        elif cid == "performance":
            objective[cid] = _obj_perf(inputs, "performance", ppd, warnings)
        elif cid == "resource_efficiency":
            objective[cid] = _obj_perf(inputs, "resource", ppd, warnings)
        elif cid == "operability":
            objective[cid] = {t: _obj_operability(inputs[t]) for t in techs}
        elif cid == "token_cost":
            objective[cid] = _obj_token_cost(inputs, obj, ppd, warnings)
        elif cid == "agent_efficiency":
            objective[cid] = _obj_agent_efficiency(inputs, obj, ppd)
        else:
            warnings.append(f"category {cid}: no objective metric is defined for it")
            objective[cid] = {t: (None, {"reason": "no objective metric defined"}) for t in techs}

    technologies: dict[str, dict] = {}
    for tech in techs:
        card = inputs[tech]["scorecard"]
        cats: dict[str, dict] = {}
        raw: dict[str, float | None] = {}      # full precision, for the overall
        for c in rubric["categories"]:
            cid, source, w = c["id"], c["source"], c["objective_weight"]
            o, details = objective.get(cid, {}).get(tech, (None, {}))
            q, qd = (None, {}) if source == "objective" else _qa_score(card, cid)
            delta = 0.0
            if (tech, cid) in deltas:
                if q is None:
                    warnings.append(f"calibration: {tech}/{cid} adjustment ignored (no QA score)")
                else:
                    delta = deltas[(tech, cid)]
            q_adj = _clamp(q + delta) if q is not None else None
            if source == "objective":
                score = o
            elif source == "qa":
                score = q_adj
            elif o is not None and q_adj is not None:
                score = w * o + (1 - w) * q_adj
            else:
                score = o if o is not None else q_adj
            d = dict(details)
            d.update(qd)
            if source == "blend":
                d["objective_weight"] = w
            if delta:
                d["qa_calibrated"] = _r(q_adj)
                d["calibration_reasons"] = reasons.get((tech, cid), [])
            raw[cid] = score
            cats[cid] = {"score": _r(score), "objective": _r(o), "qa": _r(q),
                         "calibration_delta": round(delta, 2), "details": d}
        nulls = [cid for cid, v in cats.items() if v["score"] is None]
        if nulls:
            warnings.append(f"{tech}: no data for {', '.join(nulls)} — excluded from the overall "
                            "score (weights renormalised)")
        overall = {}
        for pname, weights in rubric["profiles"].items():
            num = den = 0.0
            for cid, value in raw.items():
                wt = weights.get(cid, 0.0)
                if value is None or wt <= 0:
                    continue
                num += wt * value
                den += wt
            overall[pname] = round(num / den, 2) if den > 0 else None
        technologies[tech] = {"categories": cats, "overall": overall, "rank": None}

    dp = rubric["default_profile"]
    ranking = sorted(techs, key=lambda t: (technologies[t]["overall"].get(dp) is None,
                                           -(technologies[t]["overall"].get(dp) or 0.0), t))
    prev, prev_rank = None, 0
    for i, t in enumerate(ranking, 1):
        ov = technologies[t]["overall"].get(dp)
        if ov is None:
            continue
        if ov != prev:
            prev, prev_rank = ov, i
        technologies[t]["rank"] = prev_rank

    result = {
        "schema_version": SCHEMA_VERSION,
        "run_id": layout.run_id,
        "generated_at": util.now_iso(),
        "calibrated": calibration is not None,
        "rubric_version": rubric["version"],
        "default_profile": dp,
        "categories": [{"id": c["id"], "name": c["name"], "source": c["source"],
                        "objective_weight": c["objective_weight"]} for c in rubric["categories"]],
        "profiles": rubric["profiles"],
        "technologies": technologies,
        "ranking": ranking,
        "calibration": {
            "applied": calibration is not None,
            "max_delta": max_delta,
            "harness_exclusions": (calibration or {}).get("harness_exclusions", []),
            "commentary": (calibration or {}).get("commentary", ""),
        },
        "notes": notes,
        "warnings": warnings,
    }
    util.write_json(layout.scores_json if calibrated else layout.scores_preliminary_json, result)
    return result


def scores_path(layout: RunLayout) -> Path:
    """The best available scores file (final, else preliminary)."""
    return layout.scores_json if layout.scores_json.exists() else layout.scores_preliminary_json
