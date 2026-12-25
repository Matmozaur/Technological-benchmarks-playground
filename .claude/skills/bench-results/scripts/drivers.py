#!/usr/bin/env python3
"""Explain an agentic_bench ranking: which categories drive it, under every weight profile.

Usage:  python3 drivers.py <run_id | run dir | scores.json> [--profile NAME] [--json]

Run from agentic_dev/ (or the repo root) when passing a bare run id. Reads
scores.json (falls back to scores.preliminary.json) and prints:
  * leaderboard under every profile (rank flips are where the profile choice matters)
  * category drivers: weighted contribution spread between technologies
  * gap between #1 and #2, category by category
  * blend categories where the objective and QA components disagree (|diff| >= 3)
  * cost per technology and overall points per USD, null categories, scoring warnings
Standard library only; read-only.
"""
import json
import sys
from pathlib import Path


def resolve(arg: str) -> Path:
    p = Path(arg)
    cands = []
    if p.suffix == ".json":
        cands.append(p)
    else:
        for base in (p, Path("runs") / arg, Path("agentic_dev") / "runs" / arg):
            cands += [base / "scores.json", base / "scores.preliminary.json"]
    for c in cands:
        if c.is_file():
            return c
    raise SystemExit("no scores.json found for %r (run `python3 -m agentic_bench finalize <run_id>` first)" % arg)


def fmt(v, nd=1):
    return "-" if v is None else ("%.*f" % (nd, v))


def analyse(scores: dict, profile: str) -> dict:
    techs = scores.get("technologies") or {}
    cats = [c["id"] for c in scores.get("categories") or []]
    names = {c["id"]: c.get("name", c["id"]) for c in scores.get("categories") or []}
    profiles = scores.get("profiles") or {}
    weights = profiles.get(profile) or {}
    contrib, share = {}, {}
    for t, data in techs.items():
        cs = data.get("categories") or {}
        active = {c: weights.get(c, 0) for c in cats if (cs.get(c) or {}).get("score") is not None}
        tot = sum(active.values()) or 1.0
        share[t] = {c: w / tot for c, w in active.items()}
        contrib[t] = {c: share[t][c] * cs[c]["score"] for c in active}
    drivers = []
    for c in cats:
        vals = {t: contrib[t].get(c) for t in techs}
        present = [v for v in vals.values() if v is not None]
        if not present or not weights.get(c):
            continue
        drivers.append({
            "category": c, "name": names[c], "weight": weights.get(c, 0),
            "scores": {t: ((techs[t].get("categories") or {}).get(c) or {}).get("score") for t in techs},
            "swing": max(present) - min(present),
        })
    drivers.sort(key=lambda d: -d["swing"])
    rank_by_profile = {
        p: sorted(techs, key=lambda t: -((techs[t].get("overall") or {}).get(p) or -1)) for p in profiles
    }
    if profile == scores.get("default_profile") and scores.get("ranking"):
        ranking = list(scores["ranking"])
    else:
        ranking = rank_by_profile.get(profile) or list(techs)
    gap = []
    if len(ranking) >= 2:
        a, b = ranking[0], ranking[1]
        for c in cats:
            d = (contrib[a].get(c) or 0) - (contrib[b].get(c) or 0)
            if abs(d) >= 0.005:
                gap.append({"category": c, "delta": d})
        gap.sort(key=lambda g: -abs(g["delta"]))
    disagreements, nulls, cost = [], {}, {}
    for t, data in techs.items():
        cs = data.get("categories") or {}
        for c, v in cs.items():
            if v.get("objective") is not None and v.get("qa") is not None and abs(v["objective"] - v["qa"]) >= 3:
                disagreements.append({"technology": t, "category": c, "objective": v["objective"], "qa": v["qa"]})
        nulls[t] = [c for c in cats if (cs.get(c) or {}).get("score") is None]
        details = (cs.get("token_cost") or {}).get("details") or {}
        cost[t] = details.get("total_cost_usd")
    return {"profile": profile, "ranking": ranking, "rank_by_profile": rank_by_profile, "drivers": drivers,
            "gap": gap, "disagreements": disagreements, "nulls": nulls, "cost": cost,
            "overall": {t: (techs[t].get("overall") or {}) for t in techs}}


def main(argv) -> int:
    if not argv or "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0 if argv else 2
    args = [a for a in argv if not a.startswith("--")]
    path = resolve(args[0])
    scores = json.loads(path.read_text(encoding="utf-8"))
    profile = scores.get("default_profile") or "agentic_fit"
    if "--profile" in argv:
        i = argv.index("--profile")
        if i + 1 < len(argv):
            profile = argv[i + 1]
            args = [a for a in args if a != profile]
    res = analyse(scores, profile)
    res.update(source=str(path), calibrated=scores.get("calibrated"), warnings=scores.get("warnings") or [])
    if "--json" in argv:
        print(json.dumps(res, indent=2))
        return 0

    techs = res["ranking"]
    profs = list(res["rank_by_profile"])
    print("source: %s   calibrated: %s   profile: %s" % (path, res["calibrated"], profile))
    print("\n## Overall by profile")
    print("%-14s " % "tech" + " ".join("%-20s" % p for p in profs) + " cost_usd  pts/USD")
    for t in techs:
        ov = res["overall"].get(t, {})
        c = res["cost"].get(t)
        per = (ov.get(profile) / c) if (c and ov.get(profile) is not None) else None
        print("%-14s " % t + " ".join("%-20s" % ("%s (#%d)" % (fmt(ov.get(p), 2), res["rank_by_profile"][p].index(t) + 1))
                                      for p in profs) + " %-9s %s" % (fmt(c, 2), fmt(per, 2)))
    flips = [p for p in profs if res["rank_by_profile"][p][:1] != techs[:1]]
    if flips:
        print("leader changes under: %s" % ", ".join("%s -> %s" % (p, res["rank_by_profile"][p][0]) for p in flips))
    print("\n## Category drivers (%s; swing = spread of weighted contribution, in overall points)" % profile)
    print("%-28s %-6s " % ("category", "weight") + " ".join("%-8s" % t[:8] for t in techs) + " swing")
    for d in res["drivers"]:
        print("%-28s %-6s " % (d["name"][:28], d["weight"]) +
              " ".join("%-8s" % fmt(d["scores"].get(t)) for t in techs) + " %.2f" % d["swing"])
    if res["gap"]:
        print("\n## Gap %s vs %s (contribution difference, overall points)" % (techs[0], techs[1]))
        for g in res["gap"][:8]:
            print("  %-28s %+.2f" % (g["category"], g["delta"]))
    if res["disagreements"]:
        print("\n## Objective vs QA disagreements (|diff| >= 3)")
        for d in res["disagreements"]:
            print("  %-12s %-26s objective %s  qa %s" % (d["technology"], d["category"], fmt(d["objective"]), fmt(d["qa"])))
    nulls = {t: v for t, v in res["nulls"].items() if v}
    if nulls:
        print("\n## Null categories (excluded, weights renormalised)")
        for t, v in nulls.items():
            print("  %-12s %s" % (t, ", ".join(v)))
    if res["warnings"]:
        print("\n## Scoring warnings")
        for w in res["warnings"]:
            print("  - %s" % w)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
