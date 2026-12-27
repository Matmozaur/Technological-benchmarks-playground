"""Render the run report from results.json: report.md (tables + chart images),
report.html (self-contained, inline charts) and charts/*.svg. Every metric is
shown and compared on its own; the one composite is the weighted QA score
(weights in rubric.toml). No overall ranking."""
from __future__ import annotations

from html import escape

from . import charts, util
from .spec import describe

# chart file -> (heading, which metrics, columns)
CHARTS = [
    ("correctness", "Correctness: shared acceptance tests",
     lambda m: m["group"] in ("Correctness", "Acceptance tests by tag") and m.get("unit") == "%", 2),
    ("qa", "QA evaluation", lambda m: m["group"] == "QA evaluation", 2),
    ("agent", "Builder agent: cost and size", lambda m: m["group"] == "Builder agent", 2),
    ("performance", "Performance on the shared stress workload", lambda m: m["group"] == "Performance", 2),
]
# chart file -> (heading, x metric, y metric): quality against cost (list price) and time (builder minutes)
SCATTERS = [
    ("cost_vs_correctness", "Cost against correctness", "cost_usd", "acceptance_pass_rate"),
    ("cost_vs_qa", "Cost against QA score", "cost_usd", "qa_score"),
    ("time_vs_correctness", "Time against correctness", "minutes", "acceptance_pass_rate"),
    ("time_vs_qa", "Time against QA score", "minutes", "qa_score"),
]
ORDER = ["correctness", "qa", "agent"] + [s[0] for s in SCATTERS] + ["performance"]


def _labels(run: dict) -> dict[str, str]:
    return {t["id"]: t.get("label", t["id"]) for t in run.get("technologies", [])}


def _cell(m: dict, t: str) -> tuple[str, bool]:
    """(text, is_best) for the comparison table."""
    v = m["values"].get(t)
    text = charts.fmt(v, m.get("unit", ""))
    if (m.get("detail") or {}).get(t):
        text += f" ({m['detail'][t]})"
    best = t in (m.get("best") or []) and len(m["best"]) < len(m["values"])
    if not best and t in (m.get("ratio") or {}) and m["ratio"][t] != 1:
        text += f" ×{m['ratio'][t]:g}"
    return text, best


def _better(m: dict) -> str:
    return {"higher": "↑ higher", "lower": "↓ lower"}.get(m.get("better") or "", "")


def build_charts(results: dict, run: dict) -> dict[str, str]:
    techs, labels = results["technologies"], _labels(run)
    out = {}
    for name, _, pick, cols in CHARTS:
        svg = charts.grid([m for m in results["metrics"] if pick(m)], techs, labels, cols)
        if svg:
            out[name] = svg
    by_id = {m["id"]: m for m in results["metrics"]}
    for name, head, x, y in SCATTERS:
        if x in by_id and y in by_id:
            svg = charts.scatter(by_id[x], by_id[y], techs, labels, head)
            if svg:
                out[name] = svg
    return out


def _headings() -> dict[str, str]:
    h = {name: head for name, head, _, _ in CHARTS}
    h.update({name: head for name, head, _, _ in SCATTERS})
    return h


def _task(run: dict, spec_md: str | None) -> dict:
    """{"title", "overview": [paragraphs], "requirements": [...]} of the run's spec."""
    d = describe(spec_md) if spec_md else {"title": "", "overview": []}
    spec = run.get("spec") or {}
    d["requirements"] = [r for r in spec.get("requirements") or [] if isinstance(r, dict)]
    d["hidden"] = [r for r in spec.get("hidden_requirements") or [] if isinstance(r, dict)]
    return d


def _tradeoffs_md(results: dict, techs: list[str], labels: dict[str, str]) -> list[str]:
    """Quality against cost and time, one row per technology (the scatters as a table)."""
    by_id = {m["id"]: m for m in results["metrics"]}
    cols = [i for i in ("acceptance_pass_rate", "qa_score", "cost_usd", "tokens", "minutes") if i in by_id]
    if not cols:
        return []
    out = ["| Technology | " + " | ".join(by_id[i]["name"] for i in cols) + " |",
           "|---|" + "---:|" * len(cols)]
    for t in techs:
        cells = []
        for i in cols:
            text, best = _cell(by_id[i], t)
            cells.append(f"**{text}**" if best else text)
        out.append(f"| {labels.get(t, t)} | " + " | ".join(cells) + " |")
    return out + [""]


def _agent_models(run: dict) -> list[tuple[str, str, str, str]]:
    """[(role, model alias, exact model IDs as the subagents reported them, effort)] for the header."""
    out = []
    for role, key in (("Builder", "build"), ("QA", "qa")):
        sec = run.get(key) or {}
        reported = sec.get("model_ids") or {}
        ids = sorted({m for m in reported.values() if m})
        missing = sum(1 for m in reported.values() if not m)
        text = ", ".join(ids) if ids else "model ID not reported"
        if ids and missing:
            text += f" (not reported by {missing})"
        out.append((role, str(sec.get("model", "?")), text, str(sec.get("effort") or "?")))
    return out


def render_md(run: dict, results: dict, cards: dict, chart_files: dict[str, str],
              task: dict | None = None) -> str:
    techs, labels = results["technologies"], _labels(run)
    models = " · ".join(f"{role} model: **{alias}** (`{ids}`), effort **{effort}**"
                        for role, alias, ids, effort in _agent_models(run))
    out = [f"# {run['spec']['name']}: {run['run_id']}", "",
           f"{models} · technologies: {', '.join(labels.get(t, t) for t in techs)}", "",
           "Every metric is compared on its own; the one composite is the **QA score**, the weighted "
           "mean of the QA criteria (weights in `rubric/rubric.toml`). There is no overall ranking. "
           "**Bold** marks the best value; `×N` is how many times worse than the best.", ""]
    task = task or {}
    if task.get("title") or task.get("overview"):
        out += ["## Task", "", f"**{task.get('title') or run['spec']['name']}**", ""]
        out += [p + "\n" for p in task.get("overview") or []]
        if task.get("requirements"):
            out += [f"{len(task['requirements'])} requirements; full text in `spec/SPEC.md`.", ""]
        if task.get("hidden"):
            out += [f"{len(task['hidden'])} implied requirements, not shown to the builders (tests tagged "
                    "`implied`): `spec/harness/HIDDEN.md`.", ""]
    heads = _headings()
    order = ORDER
    if chart_files:
        out += ["## Charts", ""]
        for name in order:
            if name in chart_files:
                out += [f"### {heads[name]}", "", f"![{heads[name]}]({chart_files[name]})", ""]
    tradeoffs = _tradeoffs_md(results, techs, labels)
    if tradeoffs:
        out += ["## Quality against cost and time", ""] + tradeoffs
    out += ["## All metrics", "",
            "| Metric | Better | " + " | ".join(labels.get(t, t) for t in techs) + " |",
            "|---|---|" + "---:|" * len(techs)]
    for group in results["groups"]:
        ms = [m for m in results["metrics"] if m["group"] == group]
        if not ms:
            continue
        out.append(f"| **{group}** | |" + " |" * len(techs))
        for m in ms:
            cells = []
            for t in techs:
                text, best = _cell(m, t)
                cells.append(f"**{text}**" if best else text)
            out.append(f"| {m['name']} | {_better(m)} | " + " | ".join(cells) + " |")
    out += ["", "## What the metrics mean", ""]
    for group in results["groups"]:
        ms = [m for m in results["metrics"] if m["group"] == group and m.get("description")]
        if ms:
            out += [f"**{group}**", ""] + [f"- **{m['name']}**: {m['description'].rstrip('.')}."
                                           for m in ms] + [""]
    out += ["", "## QA findings", ""]
    order_sev = {"critical": 0, "major": 1, "minor": 2}
    for t in techs:
        card = cards.get(t) or {}
        out += [f"### {labels.get(t, t)}", "", card.get("summary") or "_No valid scorecard._", ""]
        for c, e in (card.get("scores") or {}).items():
            if isinstance(e, dict):
                out.append(f"- **{c}** {charts.fmt(e.get('score'), '/10')}/10: {e.get('justification', '')}")
        issues = sorted((i for i in card.get("issues") or [] if isinstance(i, dict)),
                        key=lambda i: order_sev.get(i.get("severity"), 3))
        if issues:
            out += ["", "Issues:"]
            out += [f"- **{i.get('severity')}** ({i.get('category')}): {i.get('title')}" for i in issues[:10]]
            if len(issues) > 10:
                out.append(f"- … {len(issues) - 10} more in `qa/{t}/scorecard.json`")
        out.append("")
    if results.get("warnings"):
        out += ["## Warnings", ""] + [f"- {w}" for w in results["warnings"]] + [""]
    return "\n".join(out)


HTML_CSS = """
:root{color-scheme:light dark;--bg:#f9f9f9;--surface:#ffffff;--ink:#191919;--mute:#666666;--rule:#e7e7e7;--strong:#c2c2c2}
@media (prefers-color-scheme:dark){:root{--bg:#0b0b0b;--surface:#191919;--ink:#efefef;--mute:#9c9c9c;--rule:#303030;--strong:#474747}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1120px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:28px;margin:0 0 6px}h2{font-size:21px;margin:40px 0 12px;padding-top:10px;border-top:3px solid var(--ink)}
h3{font-size:16px;margin:24px 0 8px}p,li{max-width:80ch}.mute{color:var(--mute)}
.card{background:var(--surface);border:1px solid var(--rule);border-radius:6px;padding:18px;margin:0 0 16px;overflow-x:auto}
.card svg{max-width:100%;height:auto}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;margin:8px 0 0}.key{display:inline-flex;align-items:center;gap:6px}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
th,td{padding:6px 10px;border-bottom:1px solid var(--rule);text-align:right;vertical-align:top;white-space:nowrap}
th:first-child,td:first-child,td:nth-child(2),th:nth-child(2){text-align:left}
th{border-bottom:2px solid var(--strong)}tr.group td{font-weight:700;padding-top:16px;text-align:left}
td.best{font-weight:700}.desc{display:block;font-size:12px;color:var(--mute);max-width:60ch}code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace}
nav{display:flex;flex-wrap:wrap;gap:4px 16px;font-weight:600;margin:12px 0 0}nav a{color:inherit}
"""


def _task_html(run: dict, task: dict | None) -> str:
    e = escape
    task = task or {}
    if not (task.get("title") or task.get("overview") or task.get("requirements")):
        return ""
    out = [f'<h2 id="task">Task</h2><div class="card"><h3>{e(task.get("title") or run["spec"]["name"])}</h3>']
    out += [f"<p>{e(p)}</p>" for p in task.get("overview") or []]
    for title, reqs in (("requirements", task.get("requirements") or []),
                        ("implied requirements, not shown to the builders", task.get("hidden") or [])):
        if not reqs:
            continue
        out.append(f"<details><summary>All {len(reqs)} {title}</summary><ul>" + "".join(
            f"<li><b>{e(str(r.get('id')))}</b> ({e(str(r.get('priority')))}) {e(str(r.get('text')))}</li>"
            for r in reqs) + "</ul></details>")
    return "".join(out) + "</div>"


def render_html(run: dict, results: dict, cards: dict, svgs: dict[str, str],
                task: dict | None = None) -> str:
    techs, labels = results["technologies"], _labels(run)
    e = escape
    heads = _headings()
    order = [n for n in ORDER if n in svgs]
    body = [f"<h1>{e(run['spec']['name'])}: {e(run['run_id'])}</h1>",
            "<p class=\"mute\">" + " · ".join(
                f"{e(role)} model <b>{e(alias)}</b> (<code>{e(ids)}</code>), effort <b>{e(effort)}</b>"
                for role, alias, ids, effort in _agent_models(run))
            + ". Every metric is compared on its own: "
            "the one composite is the QA score, the weighted mean of the QA criteria (weights in "
            "rubric/rubric.toml); there is no overall ranking. In the charts the best technology's name is bold; "
            "hover a bar for the exact value and its ratio to the best.</p>",
            charts.legend(techs, labels),
            "<nav>" + "".join(f'<a href="#{n}">{e(heads[n])}</a>' for n in order)
            + '<a href="#metrics">All metrics</a><a href="#findings">QA findings</a></nav>']
    body.append(_task_html(run, task))
    for n in order:
        body.append(f'<h2 id="{n}">{e(heads[n])}</h2><div class="card">{svgs[n]}</div>')
    body.append('<h2 id="metrics">All metrics</h2><div class="card"><table><thead><tr><th>Metric</th><th>Better</th>'
                + "".join(f"<th>{e(labels.get(t, t))}</th>" for t in techs) + "</tr></thead><tbody>")
    for group in results["groups"]:
        ms = [m for m in results["metrics"] if m["group"] == group]
        if not ms:
            continue
        body.append(f'<tr class="group"><td colspan="{len(techs) + 2}">{e(group)}</td></tr>')
        for m in ms:
            desc = f'<span class="desc">{e(m["description"])}</span>' if m.get("description") else ""
            row = f'<tr><td>{e(m["name"])}{desc}</td><td>{e(_better(m))}</td>'
            for t in techs:
                text, best = _cell(m, t)
                row += f'<td class="best">{e(text)}</td>' if best else f"<td>{e(text)}</td>"
            body.append(row + "</tr>")
    body.append("</tbody></table><p class=\"mute\">Bold = best value. ×N = N times worse than the best. "
                "Under each metric: what it measures.</p></div>")
    body.append('<h2 id="findings">QA findings</h2>')
    sev = {"critical": 0, "major": 1, "minor": 2}
    for t in techs:
        card = cards.get(t) or {}
        body.append(f'<div class="card"><h3>{e(labels.get(t, t))}</h3><p>{e(card.get("summary") or "No valid scorecard.")}</p>')
        scores = [(c, s) for c, s in (card.get("scores") or {}).items() if isinstance(s, dict)]
        if scores:
            body.append("<ul>" + "".join(f"<li><b>{e(c)}</b> {e(charts.fmt(s.get('score'), '/10'))}/10: "
                                         f"{e(str(s.get('justification', '')))}</li>" for c, s in scores) + "</ul>")
        issues = sorted((i for i in card.get("issues") or [] if isinstance(i, dict)),
                        key=lambda i: sev.get(i.get("severity"), 3))
        if issues:
            body.append("<p><b>Issues</b></p><ul>" + "".join(
                f"<li><b>{e(str(i.get('severity')))}</b> ({e(str(i.get('category')))}): {e(str(i.get('title')))}"
                f" <span class=\"mute\">— {e(str(i.get('evidence', '')))}</span></li>" for i in issues) + "</ul>")
        body.append("</div>")
    if results.get("warnings"):
        body.append("<h2>Warnings</h2><ul>" + "".join(f"<li>{e(w)}</li>" for w in results["warnings"]) + "</ul>")
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{e(run['spec']['name'])}: {e(run['run_id'])}</title><style>{HTML_CSS}</style></head>"
            f"<body><main>{''.join(body)}</main></body></html>\n")


def write(layout, results: dict, cards: dict | None = None) -> dict[str, str]:
    """Write charts/*.svg, report.md and report.html. `cards` = the valid scorecards
    (default: read from the run). Returns {chart name: path}."""
    run = layout.load_run()
    if cards is None:
        cards = {t: util.read_json(layout.scorecard(t)) for t in results["technologies"]}
    svgs = build_charts(results, run)
    if layout.charts_dir.exists():
        for old in layout.charts_dir.glob("*.svg"):
            old.unlink()
    layout.charts_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, svg in svgs.items():
        (layout.charts_dir / f"{name}.svg").write_text(svg, encoding="utf-8")
        files[name] = f"charts/{name}.svg"
    spec_md = layout.spec_dir / "SPEC.md"
    task = _task(run, spec_md.read_text(encoding="utf-8") if spec_md.is_file() else None)
    layout.report_md.write_text(render_md(run, results, cards, files, task), encoding="utf-8")
    layout.report_html.write_text(render_html(run, results, cards, svgs, task), encoding="utf-8")
    return {n: str(layout.charts_dir / f"{n}.svg") for n in svgs}
