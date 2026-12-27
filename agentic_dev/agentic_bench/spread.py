"""Several runs of the same spec, models and settings -> median and range per metric
(docs/ARCHITECTURE.md §9.4). One run is one sample of a stochastic agent; the range shows
which differences survive a repeat. Never calls a model."""
from __future__ import annotations

import statistics
from pathlib import Path

from . import util
from .charts import fmt
from .layout import RunLayout, list_runs, runs_root

MIN_RUNS = 3    # fewer runs than this say little about the spread


class SpreadError(ValueError):
    pass


def select(cfg: dict, args: list[str]) -> list[str]:
    """Run ids as given; the id of a series (`init --repeat N`) stands for all its runs."""
    out: list[str] = []
    for a in args:
        members = [r for r in list_runs(cfg) if RunLayout(cfg, r).load_run().get("series") == a]
        out += members or [a]
    out = list(dict.fromkeys(out))
    if len(out) < 2:
        raise SpreadError("give at least two runs, or the id of a series with at least two")
    return out


def summarize(values: list[float], better: str | None) -> dict:
    s = sorted(values)
    return {"n": len(s), "sum": round(sum(s), 4), "median": round(statistics.median(s), 4), "min": s[0], "max": s[-1],
            **({"worst": s[-1] if better == "lower" else s[0], "best": s[0] if better == "lower" else s[-1]}
               if better else {})}


def compute(runs: list[dict]) -> list[dict]:
    """`runs` are results.json bodies. One entry per numeric or yes/no metric:
    `values[tech]` = {n, sum, median, min, max, worst, best} and `close`: the technologies whose
    range reaches that of the best median, so these runs do not separate them from it."""
    out: list[dict] = []
    for mid in dict.fromkeys(m["id"] for r in runs for m in r["metrics"]):
        ms = [m for r in runs for m in r["metrics"] if m["id"] == mid]
        meta = ms[-1]
        raw: dict[str, list[float]] = {}
        for m in ms:
            for t, v in m["values"].items():
                if isinstance(v, (int, float)):     # booleans count as 1 and 0
                    raw.setdefault(t, []).append(float(v))
        if not raw:
            continue
        better = meta.get("better")
        values = {t: summarize(v, better) for t, v in raw.items()}
        entry = {"id": mid, "name": meta["name"], "group": meta["group"], "unit": meta.get("unit", ""), "better": better,
                 "yes_no": all(isinstance(v, bool) for m in ms for v in m["values"].values() if v is not None),
                 "values": values, "close": []}
        if better:
            sign = 1 if better == "higher" else -1
            top = max(values.values(), key=lambda v: (sign * v["median"], sign * v["worst"]))
            entry["close"] = [t for t, v in values.items() if sign * v["best"] >= sign * top["worst"]]
        out.append(entry)
    return out


def spread(cfg: dict, args: list[str]) -> dict:
    ids = select(cfg, args)
    layouts = [RunLayout(cfg, r) for r in ids]
    for lay in layouts:
        if not lay.results_json.is_file():
            raise SpreadError(f"{lay.run_id}: no results.json; finish /bench-qa and finalize it first")
    runs = [lay.load_run() for lay in layouts]
    results = [util.read_json(lay.results_json) for lay in layouts]
    if len({(lay.spec_dir / "SPEC.md").read_bytes() for lay in layouts}) > 1:
        raise SpreadError("these runs were built from different SPEC.md texts, so they are not repeats")
    for section, key in (("build", "model"), ("build", "effort"), ("qa", "model"), ("qa", "effort")):
        seen = {str((r.get(section) or {}).get(key)) for r in runs}
        if len(seen) > 1:
            raise SpreadError(f"these runs differ in {section}.{key} ({', '.join(sorted(seen))}), so they are not repeats")
    warnings = []
    for section in ("build", "qa"):
        exact = {m for r in runs for m in ((r.get(section) or {}).get("model_ids") or {}).values() if m}
        if len(exact) > 1:
            warnings.append(f"the {section} agents ran on different exact models: {', '.join(sorted(exact))}")
    harnesses = {(util.read_json(lay.harness_results(t) / "summary.json") or {}).get("harness_sha256")
                 for lay in layouts for t in lay.tech_ids()}
    if len(harnesses) > 1:
        warnings.append("the runs were measured with different harness versions: their test and performance "
                        "ranges include that difference")
    if len(ids) < MIN_RUNS:
        warnings.append(f"only {len(ids)} runs: use at least {MIN_RUNS} for a meaningful range")
    labels = {t["id"]: t.get("label", t["id"]) for r in runs for t in r["technologies"]}
    series = {r.get("series") for r in runs}
    name = series.pop() if len(series) == 1 and None not in series else f"{ids[-1]}-spread"
    body = {"schema_version": "1.0", "name": name, "runs": ids, "spec": runs[0]["spec"]["name"],
            "computed_at": util.now_iso(), "technologies": list(labels), "labels": labels,
            "metrics": compute(results), "warnings": warnings}
    out = runs_root(cfg) / name
    util.write_json(out / "spread.json", body)
    (out / "spread.md").write_text(markdown(body), encoding="utf-8")
    return {"runs": ids, "warnings": warnings, "spread": str(out / "spread.json"), "report": str(out / "spread.md"),
            "not_separated_from_best": {m["name"]: m["close"] for m in body["metrics"] if m["better"]}}


def _cell(m: dict, t: str) -> str:
    v = m["values"].get(t)
    if v is None:
        return "–"
    if m["yes_no"]:
        text = f"{v['sum']:.0f}/{v['n']} yes"
    elif v["min"] == v["max"]:
        text = fmt(v["median"], m["unit"])
    else:
        text = f"{fmt(v['median'], m['unit'])} ({fmt(v['min'], m['unit'])} to {fmt(v['max'], m['unit'])})"
    return f"**{text}**" if t in m["close"] and len(m["close"]) < len(m["values"]) else text


def markdown(body: dict) -> str:
    techs = body["technologies"]
    lines = [f"# {body['spec']}: {len(body['runs'])} runs", "",
             "Median over the runs, with the lowest and highest value in brackets. Bold: the best median and every "
             "technology whose range reaches it, which these runs do not separate from the best.", "",
             "Runs: " + ", ".join(f"`{r}`" for r in body["runs"]), ""]
    lines += [f"> **Warning:** {w}" for w in body["warnings"]] + ([""] if body["warnings"] else [])
    for group in dict.fromkeys(m["group"] for m in body["metrics"]):
        lines += [f"## {group}", "", "| Metric | " + " | ".join(body["labels"][t] for t in techs) + " |",
                  "| --- |" + " --- |" * len(techs)]
        lines += [f"| {m['name']} | " + " | ".join(_cell(m, t) for t in techs) + " |"
                  for m in body["metrics"] if m["group"] == group]
        lines.append("")
    return "\n".join(lines)
