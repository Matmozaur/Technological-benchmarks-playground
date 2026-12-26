"""Turn measurements and QA scorecards into scores.json (docs/ARCHITECTURE.md §9).

Five categories from rubric.toml. Each blends a measured part (share `measured`)
with the QA evaluator's score; whichever part exists is used alone. The overall
score is the weighted mean of the categories that have a score.
"""
from __future__ import annotations

import math
import tomllib
from pathlib import Path
from typing import Any

from . import util
from .config import get, resolve_path


def load_rubric(cfg: dict | None = None, path: str | Path | None = None) -> dict:
    p = Path(path) if path else resolve_path(get(cfg or {}, "scoring.rubric", "rubric/rubric.toml"))
    with open(p, "rb") as f:
        return tomllib.load(f)


def relative(value: float, best: float, better: str, ppd: float) -> float:
    """10 for the best value, minus `ppd` points per doubling away from it, floored at 0."""
    value, best = max(float(value), 1e-9), max(float(best), 1e-9)
    ratio = value / best if better == "lower" else best / value
    return max(0.0, min(10.0, 10.0 - ppd * math.log2(max(ratio, 1.0))))


def harness_ok(summary: dict | None) -> bool:
    b = (summary or {}).get("build") or {}
    return bool(b.get("ran")) and b.get("exit_code") == 0 and not b.get("timed_out")


def _perf_values(perf: dict | None) -> dict[str, tuple[float, str]]:
    out = {}
    for m in (perf or {}).get("metrics") or []:
        if isinstance(m, dict) and isinstance(m.get("value"), (int, float)) and m.get("better") in ("lower", "higher"):
            out[m["name"]] = (float(m["value"]), m["better"])
    return out


def compute(rubric: dict, data: dict[str, dict]) -> dict:
    """`data[tech]` = {"build": build.json, "harness": summary.json, "perf": perf.json,
    "scorecard": scorecard.json} (any may be None). Returns the scores.json body."""
    ppd = float(rubric.get("points_per_doubling", 2.5))
    cap = float(rubric.get("failed_build_cost_cap", 4.0))
    techs = list(data)
    warnings: list[str] = []

    measured: dict[str, dict[str, float | None]] = {t: {} for t in techs}
    # correctness: acceptance pass rate after a clean rebuild
    for t in techs:
        h = data[t].get("harness")
        if h is None:
            measured[t]["correctness"] = None
        elif not harness_ok(h):
            measured[t]["correctness"] = 0.0
        else:
            acc = h.get("acceptance") or {}
            total = acc.get("total") or 0
            measured[t]["correctness"] = 10.0 * (acc.get("passed") or 0) / total if total else 0.0
    # performance: mean relative score over every perf metric any technology produced
    perf = {t: _perf_values(data[t].get("perf")) for t in techs}
    names = sorted({n for t in techs for n in perf[t]})
    for t in techs:
        if not names or data[t].get("harness") is None:
            measured[t]["performance"] = None
            continue
        per_metric = []
        for n in names:
            vals = [perf[o][n][0] for o in techs if n in perf[o]]
            better = next(perf[o][n][1] for o in techs if n in perf[o])
            best = min(vals) if better == "lower" else max(vals)
            per_metric.append(relative(perf[t][n][0], best, better, ppd) if n in perf[t] else 0.0)
        measured[t]["performance"] = sum(per_metric) / len(per_metric)
    # cost: builder tokens relative to the cheapest build that works (a cheap failure sets no bar)
    tokens = {t: ((data[t].get("build") or {}).get("totals") or {}).get("total_tokens") for t in techs}

    def works(t: str) -> bool:
        if data[t].get("harness") is not None:
            return harness_ok(data[t]["harness"])
        return bool((data[t].get("build") or {}).get("delivery_valid"))
    known = {t: v for t, v in tokens.items() if isinstance(v, (int, float)) and v > 0}
    pool = [v for t, v in known.items() if works(t)] or list(known.values())
    for t in techs:
        if t not in known:
            measured[t]["cost"] = None
            continue
        s = relative(known[t], min(pool), "lower", ppd)
        measured[t]["cost"] = s if works(t) else min(s, cap)

    result: dict[str, Any] = {}
    for t in techs:
        card = data[t].get("scorecard") or {}
        cats, wsum, total = {}, 0.0, 0.0
        for c in rubric["category"]:
            cid, share = c["id"], float(c.get("measured", 0))
            m = measured[t].get(cid) if share > 0 else None
            qa_entry = (card.get("scores") or {}).get(cid) if share < 1 else None
            q = float(qa_entry["score"]) if isinstance(qa_entry, dict) and isinstance(qa_entry.get("score"), (int, float)) else None
            if m is not None and q is not None:
                score = share * m + (1 - share) * q
            else:
                score = m if m is not None else q
            if score is None:
                warnings.append(f"{t}: no score for {cid}")
            else:
                wsum += float(c["weight"])
                total += float(c["weight"]) * score
            cats[cid] = {"score": _r(score), "measured": _r(m), "qa": _r(q)}
        b = data[t].get("build") or {}
        h = data[t].get("harness") or {}
        acc = h.get("acceptance") or {}
        issues = {s: 0 for s in ("critical", "major", "minor")}
        for i in card.get("issues") or []:
            if isinstance(i, dict) and i.get("severity") in issues:
                issues[i["severity"]] += 1
        totals = b.get("totals") or {}
        result[t] = {
            "overall": _r(total / wsum) if wsum else None,
            "categories": cats,
            "facts": {
                "build_status": b.get("status"),
                "clean_rebuild": harness_ok(h) if data[t].get("harness") is not None else None,
                "acceptance_passed": acc.get("passed"), "acceptance_total": acc.get("total"),
                "tokens": totals.get("total_tokens"), "tool_calls": totals.get("tool_calls"),
                "minutes": _r((totals.get("wall_clock_s") or 0) / 60) if totals.get("wall_clock_s") else None,
                "loc": (b.get("artifacts") or {}).get("loc_total"),
                "issues": issues,
                "perf": {n: v for n, (v, _) in perf[t].items()},
            },
        }
    ranking = sorted(techs, key=lambda t: (result[t]["overall"] is None, -(result[t]["overall"] or 0), t))
    return {"weights": {c["id"]: c["weight"] for c in rubric["category"]},
            "names": {c["id"]: c["name"] for c in rubric["category"]},
            "ranking": [{"technology": t, "overall": result[t]["overall"]} for t in ranking],
            "technologies": result, "warnings": warnings}


def _r(v: float | None) -> float | None:
    return None if v is None else round(float(v), 2)


def gather(layout) -> dict[str, dict]:
    """Read every input of compute() from a run directory."""
    data = {}
    for t in layout.tech_ids():
        hr = layout.harness_results(t)
        data[t] = {"build": util.read_json(layout.build_json(t)),
                   "harness": util.read_json(hr / "summary.json"),
                   "perf": util.read_json(hr / "perf.json"),
                   "scorecard": util.read_json(layout.scorecard(t))}
    return data
