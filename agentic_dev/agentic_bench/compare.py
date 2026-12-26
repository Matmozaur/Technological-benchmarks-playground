"""Turn a run's measurements and QA scorecards into results.json (docs/ARCHITECTURE.md §9).

No weights, no overall score, no ranking. Every metric is compared on its own:
its value per technology, which technologies have the best value, and, for costs
and performance, how many times worse than the best each one is.
"""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from . import util
from .config import get, resolve_path

GROUPS = ("Correctness", "Acceptance tests by tag", "QA evaluation", "Builder agent", "Performance")


def load_rubric(cfg: dict | None = None, path: str | Path | None = None) -> dict:
    p = Path(path) if path else resolve_path(get(cfg or {}, "report.rubric", "rubric/rubric.toml"))
    with open(p, "rb") as f:
        return tomllib.load(f)


def harness_ok(summary: dict | None) -> bool:
    b = (summary or {}).get("build") or {}
    return bool(b.get("ran")) and b.get("exit_code") == 0 and not b.get("timed_out")


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def metric(mid: str, name: str, group: str, values: dict[str, Any], *, unit: str = "",
           better: str | None = None, ratio: bool = False, detail: dict[str, str] | None = None,
           description: str = "", scale_max: float | None = None) -> dict:
    """One comparable metric. `better` is "higher", "lower" or None (shown, not compared);
    booleans are better when true. With `ratio`, each value also gets `ratio`: how many
    times worse than the best (1.0 = the best)."""
    m: dict[str, Any] = {"id": mid, "name": name, "group": group, "unit": unit, "better": better,
                         "description": description, "values": values, "best": [], "ratio": {}}
    if detail:
        m["detail"] = detail
    if scale_max is not None:
        m["scale_max"] = scale_max
    present = {t: v for t, v in values.items() if v is not None and (better is None or _num(v) or isinstance(v, bool))}
    if better and present:
        if all(isinstance(v, bool) for v in present.values()):
            m["best"] = [t for t, v in present.items() if v]
        else:
            nums = {t: float(v) for t, v in present.items() if _num(v)}
            if nums:
                top = min(nums.values()) if better == "lower" else max(nums.values())
                m["best"] = [t for t, v in nums.items() if v == top]
                if ratio and top > 0:
                    m["ratio"] = {t: round(v / top if better == "lower" else (top / v if v > 0 else float("inf")), 2)
                                  for t, v in nums.items()}
                    m["ratio"] = {t: r for t, r in m["ratio"].items() if r != float("inf")}
    return m


def _tags(acceptance: dict | None) -> dict[str, list[int]]:
    """tag -> [passed, total] over the acceptance tests (a test counts under each of its tags)."""
    out: dict[str, list[int]] = {}
    for t in (acceptance or {}).get("tests") or []:
        if not isinstance(t, dict):
            continue
        for tag in t.get("tags") or ["untagged"]:
            pt = out.setdefault(tag, [0, 0])
            if t.get("status") != "skipped":
                pt[1] += 1
                pt[0] += t.get("status") == "passed"
    return out


def compute(rubric: dict, data: dict[str, dict]) -> dict:
    """`data[tech]` = {"build": build.json, "harness": summary.json, "acceptance": acceptance.json,
    "perf": perf.json, "scorecard": scorecard.json} (any may be None). Returns the results.json body."""
    techs = list(data)
    warnings: list[str] = []
    metrics: list[dict] = []
    b = {t: data[t].get("build") or {} for t in techs}
    h = {t: data[t].get("harness") for t in techs}
    for t in techs:
        if not b[t]:
            warnings.append(f"{t}: no build.json (the build was never recorded)")
        if h[t] is None:
            warnings.append(f"{t}: QA was not prepared (no clean rebuild or shared tests)")
        elif data[t].get("scorecard") is None:
            warnings.append(f"{t}: no valid QA scorecard, so the QA evaluation metrics are missing")

    # ---- correctness
    def step_ok(t: str, key: str) -> bool | None:
        if h[t] is None:
            return None
        s = h[t].get(key) or {}
        return bool(s.get("ran")) and s.get("exit_code") == 0 and not s.get("timed_out")
    metrics.append(metric("delivery_valid", "Delivery contract met", GROUPS[0],
                          {t: b[t].get("delivery_valid") for t in techs}, better="higher",
                          description="README.md and scripts/build.sh, test.sh, run.sh present"))
    metrics.append(metric("clean_rebuild", "Clean rebuild succeeds", GROUPS[0],
                          {t: (harness_ok(h[t]) if h[t] is not None else None) for t in techs}, better="higher",
                          description="scripts/build.sh on a fresh copy of the delivery"))
    metrics.append(metric("own_tests_pass", "Own tests pass", GROUPS[0],
                          {t: step_ok(t, "tests") for t in techs}, better="higher",
                          description="the builder's scripts/test.sh after the clean rebuild"))
    totals = [((h[t] or {}).get("acceptance") or {}).get("total") or 0 for t in techs]
    n_tests = max(totals) if totals else 0
    rate, detail = {}, {}
    for t in techs:
        if h[t] is None:
            rate[t] = None
            continue
        acc = h[t].get("acceptance") or {}
        passed, total = int(acc.get("passed") or 0), int(acc.get("total") or 0) or n_tests
        rate[t] = round(100.0 * passed / total, 1) if total else None
        detail[t] = f"{passed}/{total}"
    metrics.append(metric("acceptance_pass_rate", "Shared acceptance tests passed", GROUPS[0], rate, unit="%",
                          better="higher", detail=detail, scale_max=100,
                          description="the spec's shared black-box suite; 0 when the clean rebuild fails"))

    # ---- acceptance by tag
    tags = {t: _tags(data[t].get("acceptance")) for t in techs}
    for tag in sorted({g for t in techs for g in tags[t]}):
        vals, det = {}, {}
        for t in techs:
            if h[t] is None:
                vals[t] = None
            elif tag in tags[t] and tags[t][tag][1]:
                p, n = tags[t][tag]
                vals[t], det[t] = round(100.0 * p / n, 1), f"{p}/{n}"
            else:
                vals[t] = 0.0 if not harness_ok(h[t]) else None
        metrics.append(metric(f"acceptance_tag_{tag}", tag.replace("_", " "), GROUPS[1], vals, unit="%",
                              better="higher", detail=det, scale_max=100))

    # ---- QA evaluation
    for c in rubric["category"]:
        vals = {}
        for t in techs:
            e = ((data[t].get("scorecard") or {}).get("scores") or {}).get(c["id"])
            vals[t] = float(e["score"]) if isinstance(e, dict) and _num(e.get("score")) else None
        metrics.append(metric(f"qa_{c['id']}", f"QA: {c['name']}", GROUPS[2], vals, unit="/10", better="higher",
                              scale_max=10, description=c.get("summary", "")))
    for sev in ("critical", "major", "minor"):
        vals = {}
        for t in techs:
            card = data[t].get("scorecard")
            vals[t] = None if card is None else sum(1 for i in card.get("issues") or []
                                                    if isinstance(i, dict) and i.get("severity") == sev)
        metrics.append(metric(f"issues_{sev}", f"Issues found: {sev}", GROUPS[2], vals, better="lower"))

    # ---- builder agent
    tot = {t: b[t].get("totals") or {} for t in techs}
    metrics.append(metric("build_status", "Build status", GROUPS[3], {t: b[t].get("status") for t in techs}))
    metrics.append(metric("tokens", "Builder tokens", GROUPS[3], {t: tot[t].get("total_tokens") for t in techs},
                          unit="tokens", better="lower", ratio=True))
    metrics.append(metric("tool_calls", "Builder tool calls", GROUPS[3], {t: tot[t].get("tool_calls") for t in techs},
                          better="lower", ratio=True))
    metrics.append(metric("minutes", "Builder time", GROUPS[3],
                          {t: (round(tot[t]["wall_clock_s"] / 60, 1) if tot[t].get("wall_clock_s") else None) for t in techs},
                          unit="min", better="lower", ratio=True,
                          description="parallel builders share one machine, so times include contention"))
    metrics.append(metric("loc", "Lines of code", GROUPS[3],
                          {t: (b[t].get("artifacts") or {}).get("loc_total") for t in techs}, unit="lines"))
    metrics.append(metric("tooling_added", "Skills/agents the builder added", GROUPS[3],
                          {t: (len((b[t].get("extensions") or {}).get("skills") or [])
                               + len((b[t].get("extensions") or {}).get("agents") or [])) if b[t] else None
                           for t in techs}))

    # ---- performance
    perf: dict[str, dict] = {}
    for t in techs:
        for m in (data[t].get("perf") or {}).get("metrics") or []:
            if isinstance(m, dict) and m.get("name"):
                perf.setdefault(m["name"], {"meta": m, "values": {}})["values"][t] = \
                    float(m["value"]) if _num(m.get("value")) else None
    for name, p in sorted(perf.items()):
        meta = p["meta"]
        vals = {t: p["values"].get(t) for t in techs}
        metrics.append(metric(f"perf_{name}", name, GROUPS[4], vals, unit=meta.get("unit", ""),
                              better=meta.get("better") if meta.get("better") in ("higher", "lower") else None,
                              ratio=True, description=meta.get("description", "")))
    return {"schema_version": "3.0", "technologies": techs, "groups": list(GROUPS), "metrics": metrics,
            "warnings": warnings}


def gather(layout) -> dict[str, dict]:
    """Read every input of compute() from a run directory."""
    data = {}
    for t in layout.tech_ids():
        hr = layout.harness_results(t)
        data[t] = {"build": util.read_json(layout.build_json(t)),
                   "harness": util.read_json(hr / "summary.json"),
                   "acceptance": util.read_json(hr / "acceptance.json"),
                   "perf": util.read_json(hr / "perf.json"),
                   "scorecard": util.read_json(layout.scorecard(t))}
    return data
