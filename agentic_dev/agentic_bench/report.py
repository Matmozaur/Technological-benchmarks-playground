"""Render report.md from scores.json, run.json and the scorecards."""
from __future__ import annotations

from . import util


def _f(v, digits: int = 1) -> str:
    if v is None:
        return "–"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.{digits}f}"
    return f"{v:,}" if isinstance(v, int) else str(v)


def render(run: dict, scores: dict, cards: dict[str, dict | None]) -> str:
    names, techs = scores["names"], scores["technologies"]
    cats = list(names)
    labels = {t["id"]: t.get("label", t["id"]) for t in run.get("technologies", [])}
    out = [f"# {run['spec']['name']}: {run['run_id']}", "",
           f"Builder model: **{run.get('build', {}).get('model', '?')}** · "
           f"QA model: **{run.get('qa', {}).get('model', '?')}** · "
           f"weights: " + ", ".join(f"{names[c]} {scores['weights'][c]}" for c in cats), ""]

    out += ["## Ranking", "", "| # | Technology | Overall | " + " | ".join(names[c] for c in cats) + " |",
            "|---:|---|---:|" + "---:|" * len(cats)]
    for i, r in enumerate(scores["ranking"], 1):
        t = r["technology"]
        out.append(f"| {i} | {labels.get(t, t)} | **{_f(r['overall'])}** | "
                   + " | ".join(_f(techs[t]["categories"][c]["score"]) for c in cats) + " |")

    out += ["", "## Measurements", "",
            "| Technology | Build | Clean rebuild | Acceptance | Tokens | Tool calls | Minutes | LOC | Issues (crit/maj/min) |",
            "|---|---|---|---:|---:|---:|---:|---:|---|"]
    for r in scores["ranking"]:
        t = r["technology"]
        f = techs[t]["facts"]
        acc = f"{f['acceptance_passed']}/{f['acceptance_total']}" if f["acceptance_total"] else "–"
        iss = f["issues"]
        out.append(f"| {labels.get(t, t)} | {_f(f['build_status'])} | {_f(f['clean_rebuild'])} | {acc} | "
                   f"{_f(f['tokens'])} | {_f(f['tool_calls'])} | {_f(f['minutes'])} | {_f(f['loc'])} | "
                   f"{iss['critical']}/{iss['major']}/{iss['minor']} |")

    metrics = sorted({m for t in techs for m in techs[t]["facts"]["perf"]})
    if metrics:
        out += ["", "## Performance (shared workload)", "",
                "| Technology | " + " | ".join(f"`{m}`" for m in metrics) + " |", "|---|" + "---:|" * len(metrics)]
        for r in scores["ranking"]:
            t = r["technology"]
            p = techs[t]["facts"]["perf"]
            out.append(f"| {labels.get(t, t)} | " + " | ".join(_f(p.get(m), 2) for m in metrics) + " |")

    out += ["", "## QA findings", ""]
    for r in scores["ranking"]:
        t = r["technology"]
        card = cards.get(t) or {}
        out += [f"### {labels.get(t, t)}", "", card.get("summary") or "_No scorecard._", ""]
        order = {"critical": 0, "major": 1, "minor": 2}
        issues = sorted((i for i in card.get("issues") or [] if isinstance(i, dict)),
                        key=lambda i: order.get(i.get("severity"), 3))
        for i in issues[:8]:
            out.append(f"- **{i.get('severity')}** ({i.get('category')}): {i.get('title')}")
        if len(issues) > 8:
            out.append(f"- … {len(issues) - 8} more in `qa/{t}/scorecard.json`")
        out.append("")
    if scores.get("warnings"):
        out += ["## Warnings", ""] + [f"- {w}" for w in scores["warnings"]] + [""]
    return "\n".join(out)


def write(layout, scores: dict) -> None:
    cards = {t: util.read_json(layout.scorecard(t)) for t in scores["technologies"]}
    layout.report_md.write_text(render(layout.load_run(), scores, cards), encoding="utf-8")
