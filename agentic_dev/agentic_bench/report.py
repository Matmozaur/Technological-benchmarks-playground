"""Render the run report from results.json: report.md (tables + chart images),
report.html (self-contained, inline charts) and charts/*.svg.

Every comparison lists the technologies from best to worst (no bold). The one
composite is the weighted QA score; the report states its weights and formulas
(rubric.toml). There is no overall ranking."""
from __future__ import annotations

import re
from html import escape

from . import charts, util
from .compare import issue_penalties, qa_weights
from .spec import describe

# chart file -> (heading, x metric, y metric): QA score against cost (list price) and time (builder minutes)
SCATTERS = [
    ("cost_vs_qa", "QA score against builder cost", "cost_usd", "qa_score"),
    ("time_vs_qa", "QA score against builder time", "minutes", "qa_score"),
]
ORDER = [s[0] for s in SCATTERS]
COMPONENT_NAMES = {"correctness": "Correctness", "robustness": "Robustness", "design": "Design & code quality",
                   "issues": "Issues score"}
COMPONENT_SOURCE = {"correctness": "QA evaluator, 0-10", "robustness": "QA evaluator, 0-10, minus the lag penalty (below)",
                    "design": "QA evaluator, 0-10", "issues": "issues the QA evaluator found, see below"}
# breakdown columns per component; robustness shows the evaluator's score and the lag penalty
COMPONENT_COLUMNS = {"correctness": [("Correctness", "qa_correctness", "/10")],
                     "robustness": [("Robustness", "qa_robustness", "/10"), ("Lag penalty", "lag_penalty", "")],
                     "design": [("Design", "qa_design", "/10")],
                     "issues": [("Issues score", "issues_score", "/10")]}
PERF_GROUP = "Performance"


def _labels(run: dict) -> dict[str, str]:
    return {t["id"]: t.get("label", t["id"]) for t in run.get("technologies", [])}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def ranked(m: dict, techs: list[str]) -> list[str]:
    """Technologies from best to worst for metric `m` (missing values last). Metrics with
    no direction keep the run order."""
    vals = m.get("values") or {}
    better = m.get("better")
    if better not in ("higher", "lower"):
        return list(techs)

    def key(t: str):
        v = vals.get(t)
        if isinstance(v, bool):
            return (0, -float(v), techs.index(t))
        if _num(v):
            return (0, -float(v) if better == "higher" else float(v), techs.index(t))
        return (1, 0.0, techs.index(t))
    return sorted(techs, key=key)


def _value(m: dict, t: str) -> str:
    """Value text for a table cell: value, detail and how many times worse than the best."""
    v = m["values"].get(t)
    text = charts.fmt(v, m.get("unit", ""))
    if (m.get("detail") or {}).get(t):
        text += f" ({m['detail'][t]})"
    r = (m.get("ratio") or {}).get(t)
    if r is not None and r != 1:
        text += f" ×{r:g}"
    return text


def _better(m: dict) -> str:
    return {"higher": "↑ higher", "lower": "↓ lower"}.get(m.get("better") or "", "not compared")


def build_charts(results: dict, run: dict) -> dict[str, str]:
    techs, labels = results["technologies"], _labels(run)
    by_id = {m["id"]: m for m in results["metrics"]}
    out = {}
    for name, head, x, y in SCATTERS:
        if x in by_id and y in by_id:
            svg = charts.scatter(by_id[x], by_id[y], techs, labels, head)
            if svg:
                out[name] = svg
    return out


def _headings() -> dict[str, str]:
    return {name: head for name, head, _, _ in SCATTERS}


def _task(run: dict, spec_md: str | None) -> dict:
    """{"title", "overview": [paragraphs], "requirements": [...]} of the run's spec."""
    d = describe(spec_md) if spec_md else {"title": "", "overview": []}
    spec = run.get("spec") or {}
    d["requirements"] = [r for r in spec.get("requirements") or [] if isinstance(r, dict)]
    d["hidden"] = [r for r in spec.get("hidden_requirements") or [] if isinstance(r, dict)]
    return d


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


# ------------------------------------------------------------------ table models (shared by md and html)
def weights_tables(rubric: dict) -> dict:
    """How the QA score is computed: components with weights, issue penalties, perf metric weights."""
    ws = qa_weights(rubric)
    tot = sum(ws.values()) or 1.0
    lag = rubric.get("lag") or {}
    return {"lag": (float(lag.get("threshold", 10.0)), float(lag.get("per_decade", 1.0)), float(lag.get("max", 1.0))),
            "lag_metrics": list(lag.get("metrics") or []),
            "components": [(COMPONENT_NAMES.get(c, c), f"{w / tot:.0%}", COMPONENT_SOURCE.get(c, ""))
                           for c, w in ws.items()],
            "penalties": [(k, f"−{v:g}") for k, v in issue_penalties(rubric).items()]}


def breakdown(results: dict, rubric: dict, techs: list[str]) -> tuple[list[str], list[list[str]], list[str]]:
    """QA score and its components per technology, best QA score first: (header, rows, tech order)."""
    by_id = {m["id"]: m for m in results["metrics"]}
    qa = by_id.get("qa_score")
    if not qa:
        return [], [], []
    cols = [col for c in qa_weights(rubric) for col in COMPONENT_COLUMNS.get(c, []) if col[1] in by_id]
    head = ["QA score"] + [name for name, _, _ in cols] + ["Issues crit / maj / min"]
    order = ranked(qa, techs)
    rows = []
    for t in order:
        cells = [charts.fmt(qa["values"].get(t), "/10")]
        cells += [charts.fmt(by_id[mid]["values"].get(t), unit) for _, mid, unit in cols]
        counts = [by_id.get(f"issues_{s}", {}).get("values", {}).get(t) for s in ("critical", "major", "minor")]
        cells.append(" / ".join(charts.fmt(v) for v in counts))
        rows.append(cells)
    return head, rows, order


def tradeoffs(results: dict, techs: list[str]) -> tuple[list[str], list[list[str]], list[str]]:
    """QA score, acceptance, cost and time per technology, best QA score first."""
    by_id = {m["id"]: m for m in results["metrics"]}
    cols = [i for i in ("qa_score", "acceptance_pass_rate", "cost_usd", "minutes") if i in by_id]
    if "qa_score" not in by_id:
        return [], [], []
    order = ranked(by_id["qa_score"], techs)
    return [by_id[i]["name"] for i in cols], [[_value(by_id[i], t) for i in cols] for t in order], order


def ranking_rows(results: dict, techs: list[str], groups=None) -> list[tuple[str, list[tuple[dict, list[str]]]]]:
    """[(group, [(metric, technologies best first)])] for `groups` (default: all but performance)."""
    out = []
    for group in groups or [g for g in results["groups"] if g != PERF_GROUP]:
        ms = [m for m in results["metrics"] if m["group"] == group]
        if ms:
            out.append((group, [(m, ranked(m, techs)) for m in ms]))
    return out


# ------------------------------------------------------------------ markdown
def perf_rows(results: dict, techs: list[str]):
    """The performance section: every measured metric, technologies best first (no composite)."""
    return [(m, ranked(m, techs)) for m in results["metrics"] if m["group"] == PERF_GROUP]


def _md_ranked(ms, labels: dict, n: int) -> list[str]:
    out = ["| Metric | Better | " + " | ".join(str(i + 1) for i in range(n)) + " |", "|---|---|" + "---|" * n]
    for m, order in ms:
        out.append(f"| {m['name']} | {_better(m)} | "
                   + " | ".join(f"{labels.get(t, t)}: {_value(m, t)}" for t in order) + " |")
    return out + [""]


def _md_table(head: list[str], rows: list[list[str]], first: str = "Technology") -> list[str]:
    return (["| " + " | ".join([first] + head) + " |", "|---|" + "---:|" * len(head)]
            + ["| " + " | ".join(r) + " |" for r in rows] + [""])


def render_md(run: dict, results: dict, cards: dict, chart_files: dict[str, str],
              task: dict | None = None, rubric: dict | None = None) -> str:
    techs, labels = results["technologies"], _labels(run)
    rubric = rubric or {"category": []}
    models = " · ".join(f"{role} model: **{alias}** (`{ids}`), effort **{effort}**"
                        for role, alias, ids, effort in _agent_models(run))
    out = [f"# {run['spec']['name']}: {run['run_id']}", "",
           f"{models} · technologies: {', '.join(labels.get(t, t) for t in techs)}", "",
           "Every comparison lists the technologies from best to worst; `×N` is how many times worse than "
           "the best. The one composite is the **QA score** (how it is computed is below). "
           "There is no overall ranking.", ""]
    task = task or {}
    if task.get("title") or task.get("overview"):
        out += ["## Task", "", f"**{task.get('title') or run['spec']['name']}**", ""]
        out += [p + "\n" for p in task.get("overview") or []]
        if task.get("requirements"):
            out += [f"{len(task['requirements'])} requirements; full text in `spec/SPEC.md`.", ""]
        if task.get("hidden"):
            out += [f"{len(task['hidden'])} implied requirements, not shown to the builders (tests tagged "
                    "`implied`): `spec/harness/HIDDEN.md`.", ""]
    head, rows, order = breakdown(results, rubric, techs)
    if rows:
        out += ["## QA score", ""] + _md_table(head, [[labels.get(t, t)] + r for t, r in zip(order, rows)])
    w = weights_tables(rubric)
    out += ["### How the QA score is computed", "",
            "Weighted mean of these components, each 0–10 (a missing one is left out and the others "
            "renormalized):", ""]
    out += _md_table(["Weight", "Source"], [[n, wt, src] for n, wt, src in w["components"]], "Component")
    out += ["**Issues score** = 10 minus a penalty per issue, floored at 0: "
            + ", ".join(f"{k} {v}" for k, v in w["penalties"]) + ".", "",
            f"**Lag penalty**: robustness loses {w['lag'][1]:g} point per factor of 10 by which the build's worst "
            f"serving or processing metric ({', '.join(w['lag_metrics']) or 'any stress metric'}) is more than {w['lag'][0]:g}× worse than the run's best, at most {w['lag'][2]:g} "
            "(0 for a build that does not lag unacceptably). Performance itself is not part of the QA score; "
            "it has its own section below.", ""]
    heads = _headings()
    if chart_files:
        out += ["## Charts", ""]
        for name in ORDER:
            if name in chart_files:
                out += [f"### {heads[name]}", "", f"![{heads[name]}]({chart_files[name]})", ""]
    th, tr, to = tradeoffs(results, techs)
    if tr:
        out += ["## QA score against cost and time", ""] + _md_table(th, [[labels.get(t, t)] + r for t, r in zip(to, tr)])
    n = len(techs)
    pms = perf_rows(results, techs)
    if pms:
        out += ["## Performance", "", "Measured by the shared stress workload, each metric on its own, technologies "
                "best first; not part of the QA score.", ""]
        out += _md_ranked(pms, labels, n)
    out += ["## All other metrics, best first", ""]
    for group, ms in ranking_rows(results, techs):
        out += [f"### {group}", ""] + _md_ranked(ms, labels, n)
    out += ["## What the metrics mean", ""]
    for group in results["groups"]:
        ms = [m for m in results["metrics"] if m["group"] == group and m.get("description")]
        if ms:
            out += [f"**{group}**", ""] + [f"- **{m['name']}**: {m['description'].rstrip('.')}."
                                           for m in ms] + [""]
    if results.get("warnings"):
        out += ["## Warnings", ""] + [f"- {x}" for x in results["warnings"]] + [""]
    return "\n".join(out)


# ------------------------------------------------------------------ html
# The bar lists (bar_list, bar_card); the page defines --bar, --track, --mute, --surface, --rule.
BAR_CSS = """
.bars{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,480px),1fr));gap:16px}
.bars .card{background:var(--surface);border:1px solid var(--rule);border-radius:6px;padding:18px;margin:0}
.bars .card h3{margin:0 0 2px}.bars .card p{margin:0 0 8px;font-size:13px}
ol.bar{list-style:none;margin:0;padding:0}
ol.bar li{display:grid;grid-template-columns:22px 96px minmax(40px,1fr) 92px 92px;gap:10px;align-items:center;min-height:30px;max-width:none;font-size:14px;font-variant-numeric:tabular-nums}
ol.bar .pos{color:var(--mute);text-align:right}ol.bar .who{font-weight:600}ol.bar .num{text-align:right;white-space:nowrap}
ol.bar .note{color:var(--mute);font-size:12px}
.track{height:12px;background:var(--track);border-radius:0 4px 4px 0}
.fill{display:block;height:100%;min-width:2px;background:var(--bar);border-radius:0 4px 4px 0}
@media (max-width:640px){ol.bar li{grid-template-columns:18px 90px minmax(30px,1fr) 64px;gap:2px 8px}ol.bar .note{grid-column:2/-1}}
@media (forced-colors:active){.fill{background:CanvasText}}
"""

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
th:first-child,td:first-child{text-align:left}
table.rank td,table.rank th{text-align:left}
th{border-bottom:2px solid var(--strong)}tr.group td{font-weight:700;padding-top:16px;text-align:left}
.desc{display:block;font-size:12px;color:var(--mute);max-width:60ch;white-space:normal}.tech{display:block}.val{display:block;color:var(--mute);font-size:12px}
code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace}
nav{display:flex;flex-wrap:wrap;gap:4px 16px;font-weight:600;margin:12px 0 0}nav a{color:inherit}
:root{--bar:#2a78d6;--track:#ececec}@media (prefers-color-scheme:dark){:root{--bar:#3987e5;--track:#2e2e2e}}
"""+BAR_CSS


def _task_html(run: dict, task: dict | None) -> str:
    e = escape
    task = task or {}
    if not (task.get("title") or task.get("overview") or task.get("requirements")):
        return ""
    out = [f'<h2 id="task">Task</h2><div class="card"><h3>{e(task.get("title") or run["spec"]["name"])}</h3>']
    out += [f"<pre><code>{e(p[1:-1])}</code></pre>" if len(p) > 2 and p[0] == p[-1] == "`" else f"<p>{e(p)}</p>"
            for p in task.get("overview") or []]
    for title, reqs in (("requirements", task.get("requirements") or []),
                        ("implied requirements, not shown to the builders", task.get("hidden") or [])):
        if not reqs:
            continue
        out.append(f"<details><summary>All {len(reqs)} {title}</summary><ul>" + "".join(
            f"<li><b>{e(str(r.get('id')))}</b> ({e(str(r.get('priority')))}) {e(str(r.get('text')))}</li>"
            for r in reqs) + "</ul></details>")
    return "".join(out) + "</div>"


def bar_list(m: dict, techs: list[str], labels: dict) -> str:
    """One metric as horizontal bars, best first (like the website). The best build has the
    longest bar: a score is drawn against its scale (value / scale_max), any other metric by
    how close it is to the run's best (1 / times worse). Equal values share a position."""
    e = escape
    vals, unit, better = m.get("values") or {}, m.get("unit", ""), m.get("better")
    scored = unit == "/10" or m.get("scale_max")
    nums = [v for v in vals.values() if _num(v)]
    best = (max(nums) if better != "lower" else min(nums)) if nums else None
    items, pos, prev = [], 0, object()

    def who(t: str) -> str:                     # short name, full label (with version) on hover
        full = labels.get(t, t)
        return f'<span class="who" title="{e(full)}">{e(re.sub(r"\s*[(\d].*$", "", full) or full)}</span>'

    for i, t in enumerate(ranked(m, techs)):
        v = vals.get(t)
        if not _num(v):
            items.append(f'<li><span class="pos"></span>{who(t)}'
                         '<span class="track"></span><span class="num">–</span><span class="note">not measured</span></li>')
            continue
        if v != prev:
            pos, prev = i + 1, v
        r = (m.get("ratio") or {}).get(t)
        if scored:
            width = 100 * v / (m.get("scale_max") or max(nums) or 1)
            gap = round(abs(best - v), 2)
            note = "best" if gap == 0 else f"{gap:g} pt behind"
        else:
            width = 100 / r if _num(r) and r > 0 else (100 * v / (max(nums) or 1))
            note = "best" if not _num(r) or r == 1 else f"×{r:.{2 if r < 10 else 1 if r < 100 else 0}f}"
        items.append(f'<li><span class="pos">{pos}</span>{who(t)}'
                     f'<span class="track"><span class="fill" style="width:{max(0.0, min(100.0, width)):.1f}%">'
                     f'</span></span><span class="num">{e(f"{v:.2f}" if unit == "/10" else charts.fmt(v, unit))}</span>'
                     f'<span class="note">{e(note)}</span></li>')
    return f'<ol class="bar">{"".join(items)}</ol>'


def bar_card(m: dict, techs: list[str], labels: dict) -> str:
    e = escape
    how = {"higher": "Higher is better", "lower": "Lower is better"}.get(m.get("better"), "No better direction")
    if m.get("better") and not (m.get("unit") == "/10" or m.get("scale_max")):
        how += "; bar = how close to the best (best / value), ×N = N times worse"
    desc = (m.get("description") or "").strip().rstrip(".")
    text = (desc[:1].upper() + desc[1:] + ". " if desc else "") + how + "."
    return (f'<div class="card"><h3>{e(m["name"])}</h3><p class="mute">{e(text)}</p>'
            f'{bar_list(m, techs, labels)}</div>')


def _html_table(head: list[str], rows: list[list[str]], first: str = "Technology") -> str:
    e = escape
    return ("<table><thead><tr>" + "".join(f"<th>{e(h)}</th>" for h in [first] + head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")


def render_html(run: dict, results: dict, cards: dict, svgs: dict[str, str],
                task: dict | None = None, rubric: dict | None = None) -> str:
    techs, labels = results["technologies"], _labels(run)
    rubric = rubric or {"category": []}
    e = escape
    heads = _headings()
    order = [n for n in ORDER if n in svgs]
    nav = [("task", "Task"), ("qa-score", "QA score")] + [(n, heads[n]) for n in order] \
        + [("tradeoffs", "Against cost and time"), ("performance", "Performance"), ("metrics", "Other metrics")]
    body = [f"<h1>{e(run['spec']['name'])}: {e(run['run_id'])}</h1>",
            "<p class=\"mute\">" + " · ".join(
                f"{e(role)} model <b>{e(alias)}</b> (<code>{e(ids)}</code>), effort <b>{e(effort)}</b>"
                for role, alias, ids, effort in _agent_models(run))
            + ". Every comparison lists the technologies from best to worst; ×N is how many times worse "
              "than the best. The one composite is the QA score (how it is computed is shown with it); "
              "there is no overall ranking.</p>",
            "<nav>" + "".join(f'<a href="#{i}">{e(t)}</a>' for i, t in nav) + "</nav>"]
    body.append(_task_html(run, task))
    head, rows, border = breakdown(results, rubric, techs)
    w = weights_tables(rubric)
    body.append('<h2 id="qa-score">QA score</h2>')
    qa = next((m for m in results["metrics"] if m["id"] == "qa_score"), None)
    if qa:
        body.append('<div class="card">' + bar_list(qa, techs, labels) + "</div>")
    if rows:
        body.append('<div class="card">' + _html_table(head, [[labels.get(t, t)] + r for t, r in zip(border, rows)])
                    + "</div>")
    body.append('<div class="card"><h3>How the QA score is computed</h3><p>Weighted mean of these components, each '
                "0–10 (a missing one is left out and the others renormalized):</p>"
                + _html_table(["Weight", "Source"], [list(c) for c in w["components"]], "Component")
                + "<p><b>Issues score</b> = 10 minus a penalty per issue, floored at 0: "
                + e(", ".join(f"{k} {v}" for k, v in w["penalties"])) + ".</p>"
                + f"<p><b>Lag penalty</b>: robustness loses {w['lag'][1]:g} point per factor of 10 by which the "
                  f"build's worst serving or processing metric ({', '.join(w['lag_metrics']) or 'any stress metric'}) is more than {w['lag'][0]:g}× worse than the run's best, at most "
                  f"{w['lag'][2]:g} (0 for a build that does not lag unacceptably). Performance itself is not part "
                  "of the QA score; it has its own section below.</p></div>")
    for n in order:
        body.append(f'<h2 id="{n}">{e(heads[n])}</h2><div class="card">{svgs[n]}</div>')
    th, tr, to = tradeoffs(results, techs)
    if tr:
        body.append('<h2 id="tradeoffs">QA score against cost and time</h2><div class="card">'
                    + _html_table(th, [[labels.get(t, t)] + r for t, r in zip(to, tr)]) + "</div>")
    n = len(techs)

    def rank_table(groups) -> str:
        out = ['<table class="rank"><thead><tr><th>Metric</th><th>Better</th>'
               + "".join(f"<th>{i + 1}</th>" for i in range(n)) + "</tr></thead><tbody>"]
        for group, ms in groups:
            if group:
                out.append(f'<tr class="group"><td colspan="{n + 2}">{e(group)}</td></tr>')
            for m, rank in ms:
                desc = f'<span class="desc">{e(m["description"])}</span>' if m.get("description") else ""
                row = f'<tr><td>{e(m["name"])}{desc}</td><td>{e(_better(m))}</td>'
                row += "".join(f'<td><span class="tech">{e(labels.get(t, t))}</span>'
                               f'<span class="val">{e(_value(m, t))}</span></td>' for t in rank)
                out.append(row + "</tr>")
        return "".join(out) + "</tbody></table>"

    pms = perf_rows(results, techs)
    if pms:
        body.append('<h2 id="performance">Performance</h2><p class="mute">Measured by the shared stress workload, '
                    "each metric on its own, technologies best first; not part of the QA score.</p>")
        body.append('<div class="bars">' + "".join(bar_card(m, techs, labels) for m, _ in pms) + "</div>")
    body.append('<h2 id="metrics">All other metrics, best first</h2><div class="card">'
                + rank_table(ranking_rows(results, techs)))
    body.append("<p class=\"mute\">Each row runs from the best technology to the worst. "
                "×N = N times worse than the best. Under each metric: what it measures.</p></div>")
    if results.get("warnings"):
        body.append("<h2>Warnings</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in results["warnings"]) + "</ul>")
    return (f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{e(run['spec']['name'])}: {e(run['run_id'])}</title><style>{HTML_CSS}</style></head>"
            f"<body><main>{''.join(body)}</main></body></html>\n")


def write(layout, results: dict, cards: dict | None = None, rubric: dict | None = None) -> dict[str, str]:
    """Write charts/*.svg, report.md and report.html. `cards` = the valid scorecards
    (default: read from the run). Returns {chart name: path}."""
    from .compare import load_rubric
    run = layout.load_run()
    rubric = rubric or load_rubric()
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
    layout.report_md.write_text(render_md(run, results, cards, files, task, rubric), encoding="utf-8")
    layout.report_html.write_text(render_html(run, results, cards, svgs, task, rubric), encoding="utf-8")
    return {n: str(layout.charts_dir / f"{n}.svg") for n in svgs}
