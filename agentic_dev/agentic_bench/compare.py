"""Turn a run's measurements and QA scorecards into results.json (docs/ARCHITECTURE.md §9).

Every metric is compared on its own: its value per technology, which technologies
have the best value, and, for costs and performance, how many times worse than the
best each one is. The one composite is the QA score (`qa_score`): the weighted mean
of the four QA criteria, weights from rubric.toml. There is no overall ranking.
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


def qa_weights(rubric: dict) -> dict[str, float]:
    """category id -> weight from rubric.toml (a category without `weight` counts 1)."""
    return {c["id"]: float(c.get("weight", 1.0)) for c in rubric["category"]}


def qa_score(rubric: dict, card: dict | None) -> float | None:
    """Weighted mean (0-10) of the QA scores in `card`, weights from rubric.toml. A missing
    category is left out and the remaining weights are renormalized; None if no score at all."""
    scores = (card or {}).get("scores") or {}
    total = wsum = 0.0
    for cid, w in qa_weights(rubric).items():
        e = scores.get(cid)
        if isinstance(e, dict) and _num(e.get("score")) and w > 0:
            total += w * float(e["score"])
            wsum += w
    return round(total / wsum, 2) if wsum else None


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
        if harness_ok(h[t]) and acc.get("ran") is False:    # still waiting for the evaluator's adapter
            rate[t] = None
            warnings.append(f"{t}: the shared suites did not run ({acc.get('reason', 'unknown')})")
            continue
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
                              better="higher", detail=det, scale_max=100,
                              description=f"share of the shared acceptance tests tagged `{tag}` that passed"))

    # ---- QA evaluation
    weights = qa_weights(rubric)
    wtot = sum(weights.values()) or 1.0
    metrics.append(metric("qa_score", "QA score (weighted)", GROUPS[2],
                          {t: qa_score(rubric, data[t].get("scorecard")) for t in techs}, unit="/10",
                          better="higher", scale_max=10,
                          description="weighted mean of the QA criteria: " + ", ".join(
                              f"{c['id']} {weights[c['id']] / wtot:.0%}" for c in rubric["category"])))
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
        metrics.append(metric(f"issues_{sev}", f"Issues found: {sev}", GROUPS[2], vals, better="lower",
                              description=f"{sev} issues the QA evaluator found and backed with evidence "
                                          "(severities in rubric/RUBRIC.md)"))

    # ---- builder agent
    tot = {t: b[t].get("totals") or {} for t in techs}
    metrics.append(metric("build_status", "Build status", GROUPS[3], {t: b[t].get("status") for t in techs},
                          description="how the builder subagent ended: succeeded, failed or budget_exceeded"))
    use = {t: b[t].get("usage") or {} for t in techs}
    for t in techs:
        if b[t] and not use[t]:
            warnings.append(f"{t}: tokens and cost were not measured (no transcript when the build was recorded)")
        elif use[t] and use[t].get("cost_usd") is None:
            warnings.append(f"{t}: no cost, because a model it used has no entry in config.toml [prices]")
    metrics.append(metric("cost_usd", "Builder cost", GROUPS[3], {t: use[t].get("cost_usd") for t in techs},
                          unit="$", better="lower", ratio=True,
                          description="API list price of every token the builder and its helper subagents used"))
    metrics.append(metric("tokens", "Builder tokens", GROUPS[3], {t: use[t].get("total") for t in techs},
                          unit="tokens", better="lower", ratio=True,
                          detail={t: f"{use[t]['output'] / 1000:.0f}K output" for t in techs if use[t]},
                          description="input, cached and output tokens summed over every request. Each request reads "
                                      "the context again, mostly from the cache at a fraction of the price, so this "
                                      "is not proportional to cost"))
    metrics.append(metric("tool_calls", "Builder tool calls", GROUPS[3], {t: tot[t].get("tool_calls") for t in techs},
                          better="lower", ratio=True,
                          description="tool calls (edits, commands, reads) the builder subagent made"))
    metrics.append(metric("minutes", "Builder time", GROUPS[3],
                          {t: (round(tot[t]["wall_clock_s"] / 60, 1) if tot[t].get("wall_clock_s") else None) for t in techs},
                          unit="min", better="lower", ratio=True,
                          description="parallel builders share one machine, so times include contention"))
    metrics.append(metric("loc", "Lines of code", GROUPS[3],
                          {t: (b[t].get("artifacts") or {}).get("loc_total") for t in techs}, unit="lines",
                          description="non-blank lines of source the builder delivered, tests included, "
                                      "installed dependencies left out"))
    metrics.append(metric("tooling_added", "Skills/agents the builder added", GROUPS[3],
                          {t: (len((b[t].get("extensions") or {}).get("skills") or [])
                               + len((b[t].get("extensions") or {}).get("agents") or [])) if b[t] else None
                           for t in techs},
                          description="project skills and subagents the builder created for itself while it ran"))

    # ---- performance
    size = {t: ((h[t] or {}).get("program_size") or {}).get("mb") for t in techs}
    metrics.append(metric("program_size_mb", "program_size_mb", GROUPS[4], size, unit="MB", better="lower",
                          ratio=True,
                          description="program size: on-disk size of the delivery after the clean rebuild (sources, "
                                      "build outputs and the dependencies it installed, such as a virtualenv), "
                                      "without .git, the spec copies and the build caches listed in the "
                                      "technology profile; runtimes installed outside the delivery are not counted"))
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
