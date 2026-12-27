#!/usr/bin/env python3
"""Static website of the published agentic_dev runs (stdlib only, no model calls).

    build.py add <run_id>   copy a finalized run from agentic_dev/runs/ into published/
    build.py build          published/ -> _site/
    build.py deploy         have GitHub build and publish the site from main

Only runs in published/ appear on the site. The main page sums up every task and links
to one dashboard per task (its runs combined by median); each run page is the run's own
report.html, unchanged except for links back.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
from html import escape as e
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "agentic_dev"))
from agentic_bench import compare, report  # noqa: E402
from agentic_bench.charts import fmt  # noqa: E402

PUBLISHED, SITE, RUNS = HERE / "published", HERE / "_site", REPO / "agentic_dev" / "runs"
GITHUB = "https://github.com/Matmozaur/Technological-benchmarks-playground"
WORKFLOW = "website.yml"
SOURCES = ("website", "agentic_dev/agentic_bench", "agentic_dev/rubric", ".github/workflows")    # what the site is built from
FILES = ("run.json", "results.json", "report.html")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
PRIVATE_PATH = re.compile(r"/home/|/Users/|/mnt/[a-z]/|[A-Z]:\\Users")
TITLES = {"qa_score": "QA score", "acceptance_pass_rate": "Acceptance tests passed",
          "cost_usd": "Builder cost", "minutes": "Builder time",
          "program_size_mb": "Program size", "perf_peak_rss_mb": "Peak memory", "perf_startup_s": "Server start-up",
          "perf_startup_time_ms": "CLI start-up", "perf_wall_time_summary_s": "Summary of 1M lines",
          "perf_wall_time_top_s": "Top 10 of 1M lines", "perf_memory_growth_ratio_4x": "Memory growth, 4x lines", "perf_recovery_s": "Restart with data",
          "perf_mixed_rps": "Mixed throughput", "perf_write_rps": "Write throughput",
          "perf_mixed_p99_ms": "Mixed load p99 latency", "perf_directory_calls": "Upstream calls"}
UNIT_SUFFIX = re.compile(r"_(ms|s|mb|rps)$")    # for metrics without a title above
BLURBS = {"qa_score": "Weighted mean of the evaluator's correctness, robustness and design and the issues found; performance is shown separately.",
          "acceptance_pass_rate": "Share of the task's shared black-box tests that the build passes.",
          "cost_usd": "API list price of every token the builder agent used.",
          "minutes": "How long the builder agent worked. Builders run in parallel on one machine."}


class SiteError(Exception):
    pass


# ------------------------------------------------------------------------ data
def load_run(d: Path) -> dict:
    if not RUN_ID.fullmatch(d.name):
        raise SiteError(f"{d.name}: not a valid run id")
    missing = [f for f in FILES if not (d / f).is_file()]
    if missing:
        raise SiteError(f"{d.name}: missing {', '.join(missing)}. Finalize the run first: "
                        f"cd agentic_dev && python3 -m agentic_bench finalize {d.name}")
    run = json.loads((d / "run.json").read_text(encoding="utf-8"))
    results = json.loads((d / "results.json").read_text(encoding="utf-8"))
    metrics = {m["id"]: m for m in results["metrics"]}
    if "qa_score" not in metrics:
        raise SiteError(f"{d.name}: finalized by an older version (no QA score). Regenerate it: "
                        f"cd agentic_dev && python3 -m agentic_bench finalize {d.name}")
    if "cost_usd" not in metrics:
        raise SiteError(f"{d.name}: measured by an older version (no builder cost). Measure it again: cd agentic_dev && "
                        f"python3 -m agentic_bench remeasure {d.name} && python3 -m agentic_bench finalize {d.name}")
    if all(v is None for v in metrics["qa_score"]["values"].values()):
        raise SiteError(f"{d.name}: no technology has a QA score yet; finish /bench-qa first")
    html = (d / "report.html").read_text(encoding="utf-8")
    labels = {t["id"]: t.get("label", t["id"]) for t in run["technologies"]}
    return {"id": d.name, "run": run, "results": results, "metrics": metrics, "html": html, "labels": labels,
            "techs": results["technologies"], "task": task_of(html, run["spec"]["name"])}


def load_published(root: Path) -> list[dict]:
    """Every published run, newest first."""
    dirs = [d for d in root.iterdir() if d.is_dir()] if root.is_dir() else []
    return sorted((load_run(d) for d in dirs), key=lambda r: (r["run"].get("created_at", ""), r["id"]), reverse=True)


def task_of(html: str, fallback: str) -> tuple[str, str]:
    """(title, overview) of the report's Task card, still HTML-escaped: its opening paragraphs
    (and example code) until about 200 characters, never the requirement lists."""
    m = re.search(r'<h2 id="task">.*?<h3>(.*?)</h3>(.*?)(?:<details|</div>)', html, re.S)
    if not m:
        return e(fallback), ""
    parts, size = [], 0
    for block in re.findall(r"<p>.*?</p>|<pre>.*?</pre>", m.group(2), re.S):
        parts.append(block)
        size += len(re.sub(r"<[^>]+>", "", block))
        if size >= 200 and not block.rstrip("</p>").endswith(":"):
            break
    return m.group(1), "".join(parts)


def short_name(label: str) -> str:
    """The technology without its version: "C# (.NET 10)" -> "C#", "Python 3.12" -> "Python"."""
    return re.sub(r"\s*[(\d].*$", "", label) or label


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def site_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "task"


def by_task(runs: list[dict]) -> list[tuple[str, list[dict]]]:
    """[(task name, its runs newest first)], the task with the newest run first."""
    groups: dict[str, list[dict]] = {}
    for r in runs:                                   # runs come newest first
        groups.setdefault(r["run"]["spec"]["name"], []).append(r)
    return list(groups.items())


def aggregate(runs: list[dict]) -> dict[str, dict]:
    """Every metric of a task's runs, as one: each technology's value is the median over the
    runs that measured it (`runs` says how many). Times-worse ratios are recomputed from the
    medians. The newest run's metadata (name, unit, direction, description) wins."""
    out: dict[str, dict] = {}
    vals: dict[str, dict[str, list[float]]] = {}
    for r in runs:
        for mid, m in r["metrics"].items():
            out.setdefault(mid, {k: v for k, v in m.items() if k not in ("values", "ratio", "best", "detail")})
            for t, v in (m.get("values") or {}).items():
                if is_num(v):
                    vals.setdefault(mid, {}).setdefault(t, []).append(float(v))
    for mid, agg in out.items():
        got = vals.get(mid, {})
        agg["values"] = {t: statistics.median(v) for t, v in got.items()}
        agg["runs"] = {t: len(v) for t, v in got.items()}
        nums, agg["ratio"] = list(agg["values"].values()), {}
        if agg.get("better") in ("higher", "lower") and nums and agg.get("unit") not in ("%", "/10") and min(nums) > 0:
            lower = agg["better"] == "lower"
            best = min(nums) if lower else max(nums)
            agg["ratio"] = {t: round(v / best if lower else best / v, 2) for t, v in agg["values"].items()}
    return out


def task_techs(runs: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Technologies of a task's runs (newest run's order first) and their labels (newest wins)."""
    techs: list[str] = []
    labels: dict[str, str] = {}
    for r in reversed(runs):
        labels.update(r["labels"])
    for r in runs:
        techs += [t for t in r["techs"] if t not in techs]
    return techs, labels


def position(m: dict, t: str) -> int | None:
    """1 + the number of technologies strictly better on metric m (ties share a position)."""
    v = m["values"].get(t)
    if not is_num(v) or m.get("better") not in ("higher", "lower"):
        return None
    if m["better"] == "lower":
        return 1 + sum(1 for o in m["values"].values() if is_num(o) and o < v)
    return 1 + sum(1 for o in m["values"].values() if is_num(o) and o > v)


def titled(m: dict) -> dict:
    """The metric with its website title as its name."""
    name = TITLES.get(m["id"]) or UNIT_SUFFIX.sub("", m["name"].removeprefix("perf_")).replace("_", " ")
    return {**m, "name": name[:1].upper() + name[1:], "description": BLURBS.get(m["id"]) or m.get("description", "")}


def join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def best_of(m: dict, names: dict[str, str]) -> str:
    """'Go ($0.45)' for the best value of m; ties joined with 'and'."""
    nums = {t: v for t, v in m["values"].items() if is_num(v)}
    if not nums:
        return "–"
    top = (min if m["better"] == "lower" else max)(nums.values())
    who = join([names.get(t, t) for t, v in nums.items() if v == top])
    return f"{who} ({fmt(top, m.get('unit', ''))})"


def highlights(agg: dict, techs: list[str], names: dict[str, str]) -> list[str]:
    """A few lines that sum up one task's comparison (HTML)."""
    out = []
    qa = agg.get("qa_score")
    if qa and qa["values"]:
        top = [t for t in report.ranked(qa, techs) if is_num(qa["values"].get(t))][:3]
        out.append("<b>Highest QA score</b>: " + " · ".join(f'{e(names.get(t, t))} {qa["values"][t]:.2f}' for t in top))
    for mid, what in (("acceptance_pass_rate", "Most acceptance tests passed"), ("cost_usd", "Cheapest build"),
                      ("minutes", "Quickest build")):
        if agg.get(mid, {}).get("values"):
            out.append(f"<b>{what}</b>: {e(best_of(agg[mid], names))}")
    perf = perf_metrics(agg)
    if perf:
        wins = {t: sum(1 for m in perf if position(m, t) == 1) for t in techs}
        most = max(wins.values())
        lead = join([names.get(t, t) for t in techs if wins[t] == most])
        out.append(f"<b>Best on the most performance metrics</b>: {e(lead)} ({most} of {len(perf)})")
    return out


def perf_metrics(agg: dict) -> list[dict]:
    return [m for m in agg.values() if m["group"] == "Performance" and m.get("better") in ("higher", "lower")
            and m["values"]]


def summary_html(tasks: list[tuple[str, list[dict]]], names: dict[str, str]) -> str:
    """Median QA score of every technology on every task, with its position within the task."""
    aggs = [(name, aggregate(runs)["qa_score"]) for name, runs in tasks]
    head = "".join(f'<th scope="col"><a href="tasks/{e(site_slug(n))}/index.html">{e(n)}</a></th>' for n, _ in aggs)
    rows = []
    for t in sorted(names, key=lambda t: names[t].lower()):
        cells = []
        for _, qa in aggs:
            v, pos = qa["values"].get(t), position(qa, t)
            cells.append('<td class="mute">–</td>' if not is_num(v) else
                         f'<td{" class=first" if pos == 1 else ""}>{v:.2f} <span class="pos">#{pos}</span></td>')
        rows.append(f'<tr><th scope="row">{e(names[t])}</th>{"".join(cells)}</tr>')
    return (f'<div class="scroll" tabindex="0" role="region" aria-label="QA score per task"><table class="ranks">'
            f'<thead><tr><th scope="col">Technology</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def model_text(run: dict, key: str) -> str:
    sec = run.get(key) or {}
    ids = sorted({m for m in (sec.get("model_ids") or {}).values() if m})
    text = ", ".join(ids) or str(sec.get("model") or "unknown")
    return text + (f', {sec["effort"]} effort' if sec.get("effort") else "")


def runs_note(runs: list[dict]) -> str:
    n = len(runs)
    return ("One run so far: the values are that run's." if n == 1 else
            f"Values are medians over {n} runs of this task, each technology over the runs it took part in.")


def task_card(name: str, runs: list[dict], names: dict[str, str]) -> str:
    title, overview = runs[0]["task"]
    techs, _ = task_techs(runs)
    href = f"tasks/{e(site_slug(name))}/index.html"
    date = str(runs[0]["run"].get("created_at", ""))[:10]
    items = "".join(f"<li>{x}</li>" for x in highlights(aggregate(runs), techs, names))
    return (f'<article class="run"><h3><a href="{href}">{title}</a></h3>'
            f'<p class="mute">{len(runs)} run{"s" if len(runs) != 1 else ""} · {len(techs)} technologies · '
            f'latest <time datetime="{e(date)}">{e(date)}</time>. {e(runs_note(runs))}</p>'
            + overview +
            f'<ul class="highlights">{items}</ul><p><a class="more" href="{href}">Open the {e(name)} dashboard →</a></p>'
            "</article>")


def old_harness_html(runs: list[dict]) -> str:
    """Caveats of runs measured before results.json recorded the harness version: their load
    client was the bottleneck and start-up time had a 0.1 s step. Newer runs have neither limit."""
    old = [r["id"] for r in runs if not r["results"].get("harness_sha256")]
    if not old:
        return ""
    which = ", ".join(f"<code>{e(i)}</code>" for i in old)
    return (f"<li>Measured with an older test client: {which}. There, throughput is capped at about 4,000 requests per "
            "second, so only clearly slower builds stand out, and start-up time has a step of 0.1 s.</li>\n")


def shell(title: str, body: str, nav: str, root: str = "") -> str:
    css = (HERE / "style.css").read_text(encoding="utf-8") + report.BAR_CSS
    desc = "Which technology lets an AI agent deliver correct, robust software on its own, and at what cost? Benchmark results."
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><meta name="description" content="{desc}">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{desc}">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath fill='%23257de0' d='M1 2h14v3H1zM1 7h10v3H1zM1 12h6v3H1z'/%3E%3C/svg%3E">
<style>{css}</style></head><body>
<header><div class="wrap"><a class="brand" href="{root}index.html">Agentic development benchmark</a>
<nav aria-label="Main">{nav}<a href="{root}index.html#method">Method</a><a href="{GITHUB}">GitHub</a></nav></div></header>
<main class="wrap">
{body}
</main></body></html>
"""


def index_html(runs: list[dict]) -> str:
    names: dict[str, str] = {}
    for r in reversed(runs):    # the newest run's label wins
        names.update({t: short_name(r["labels"].get(t, t)) for t in r["techs"]})
    tasks = by_task(runs)
    if runs:
        count = lambda n, one, many: f"<b>{n}</b> {one if n == 1 else many}"  # noqa: E731
        facts = " · ".join((count(len(runs), "run", "runs"), count(len(names), "technology", "technologies"),
                            count(len(tasks), "task", "tasks")))
        results = f"""<h2 id="summary">Summary</h2>
<p>Median QA score of each technology on each task, with its position within that task (#1 is best; equal scores share a position).
There is no overall winner: tasks differ, and which measure matters depends on what you are building.</p>
{summary_html(tasks, names)}
<h2 id="tasks">Tasks</h2><p>Each dashboard combines the task's runs by median and ranks every measure on its own, with links to the full reports.</p>
{"".join(task_card(n, rs, names) for n, rs in tasks)}"""
        nav = '<a href="#summary">Summary</a><a href="#tasks">Tasks</a>'
    else:
        facts = "No results published yet"
        results = ('<h2 id="tasks">Tasks</h2><p>No runs have been published yet. The summary and dashboards appear '
                   "here with the first one.</p>")
        nav = '<a href="#tasks">Tasks</a>'
    ws = compare.qa_weights(compare.load_rubric())
    weights = ", ".join(f"{c} {w / sum(ws.values()):.0%}" for c, w in ws.items())
    return shell("Agentic development benchmark", f"""<h1>Which technology lets an AI agent ship working software on its own?</h1>
<p class="lede">The same task goes to one AI agent per technology. Each builds it alone, in one shot, with nobody to answer questions.
Then every result is rebuilt, tested and graded the same way.</p>
<p class="facts">{facts}</p>
{results}
<h2 id="method">Method</h2>
<ol class="steps">
<li><b>Build.</b> One isolated agent per technology gets the same brief, model and limits. It cannot see the other builds.</li>
<li><b>Test.</b> Every delivery is rebuilt from a clean copy, then runs the task's shared acceptance tests and stress workload. No model is involved.</li>
<li><b>Grade.</b> A separate evaluator agent per technology attacks the program with invalid input and stress, reviews the code, and scores it from 0 to 10 with evidence.</li>
</ol>
<p>The QA score is the weighted mean of the evaluator's correctness, robustness and design scores and a score for the issues found: {weights}. Performance is not part of it: a build that runs more than 10 times slower than the best loses up to 1 robustness point (lag penalty), and each performance metric is ranked on its own on the task dashboards.</p>
<h3>Read the numbers with care</h3>
<ul>
<li>One run is one sample. Agents vary between attempts, so small gaps may be noise. Repeated runs of a task are combined by median.</li>
<li>QA scores are judgements by a model, backed by evidence listed in each report.</li>
{old_harness_html(runs)}<li>Performance values depend on the machine. Compare them within a task.</li>
</ul>""", nav)


def task_html(name: str, runs: list[dict]) -> str:
    """The dashboard of one task: its runs combined by median, every measure ranked on its own."""
    agg = aggregate(runs)
    techs, labels = task_techs(runs)
    title, overview = runs[0]["task"]
    out = ['<p><a href="../../index.html">← All tasks</a></p>', f"<h1>{title}</h1>",
           overview,
           f'<p class="facts">{e(runs_note(runs))} The full task description and every requirement are in the '
           f'<a href="../../runs/{e(runs[0]["id"])}/index.html">latest report</a>.</p>']
    qa = agg.get("qa_score")
    if qa and qa["values"]:
        out.append('<h2 id="qa">QA score</h2><div class="bars"><div class="card">'
                   + report.bar_list(qa, techs, labels) + "</div></div>")
        cols = [(i, h) for i, h in (("qa_correctness", "Correctness"), ("qa_robustness_adj", "Robustness"),
                                    ("qa_design", "Design"), ("issues_score", "Issues score"),
                                    ("lag_penalty", "Lag penalty")) if i in agg]
        rows = "".join(
            f'<tr><th scope="row">{e(labels.get(t, t))}</th><td>{e(fmt(qa["values"].get(t), "/10"))}</td>'
            + "".join(f'<td>{e(fmt(agg[i]["values"].get(t), agg[i].get("unit", "")))}</td>' for i, _ in cols)
            + "</tr>" for t in report.ranked(qa, techs))
        out.append('<div class="scroll" tabindex="0" role="region" aria-label="QA score components"><table><thead><tr>'
                   '<th scope="col">Technology</th><th scope="col">QA score</th>'
                   + "".join(f'<th scope="col">{h}</th>' for _, h in cols)
                   + f"</tr></thead><tbody>{rows}</tbody></table></div>")
    head = [agg[i] for i in ("acceptance_pass_rate", "cost_usd", "minutes") if agg.get(i, {}).get("values")]
    if head:
        out.append('<h2 id="quality">Quality and cost</h2><div class="bars">'
                   + "".join(report.bar_card(titled(m), techs, labels) for m in head) + "</div>")
    perf = perf_metrics(agg)
    if perf:
        out.append('<h2 id="performance">Performance of the delivered programs</h2><p class="mute">Measured by the '
                   "task's shared stress workload; not part of the QA score. Values depend on the machine.</p>"
                   '<div class="bars">' + "".join(report.bar_card(titled(m), techs, labels) for m in perf) + "</div>")
    items = "".join(
        f'<li><a href="../../runs/{e(r["id"])}/index.html">{e(r["id"])}</a> '
        f'<span class="mute">· {e(str(r["run"].get("created_at", ""))[:10])} · {len(r["techs"])} technologies · '
        f'built by {e(model_text(r["run"], "build"))} · graded by {e(model_text(r["run"], "qa"))}'
        + (f' · {len(r["results"]["warnings"])} warning(s)' if r["results"].get("warnings") else "") + "</span></li>"
        for r in runs)
    out.append(f'<h2 id="runs">Runs</h2><p>Each full report has the QA score with its weights, the charts and every '
               f'metric ranked best first.</p><ul class="runs">{items}</ul>')
    nav = '<a href="#qa">QA score</a><a href="#performance">Performance</a><a href="#runs">Runs</a>'
    return shell(f"{name}: agentic development benchmark", "\n".join(out), nav, "../../")


def run_page(r: dict) -> str:
    """The run's own report plus one link back to the main page."""
    if r["html"].count("<main>") != 1:
        raise SiteError(f"{r['id']}: report.html has an unexpected structure (no single <main>)")
    task = r["run"]["spec"]["name"]
    back = (f'<p><a href="../../index.html" style="color:inherit">← All tasks</a> · '
            f'<a href="../../tasks/{e(site_slug(task))}/index.html" style="color:inherit">{e(task)} dashboard</a></p>')
    return r["html"].replace("<main>", "<main>" + back)


# -------------------------------------------------------------------- commands
def build(published: Path = PUBLISHED, site: Path = SITE) -> list[dict]:
    runs = load_published(published)
    pages = {"index.html": index_html(runs), ".nojekyll": ""}
    pages.update({f"runs/{r['id']}/index.html": run_page(r) for r in runs})
    pages.update({f"tasks/{site_slug(name)}/index.html": task_html(name, rs) for name, rs in by_task(runs)})
    if site.exists():
        shutil.rmtree(site)
    for rel, text in pages.items():
        out = site / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        if PRIVATE_PATH.search(text):
            print(f"warning: {rel} contains a local file path; check it before deploying", file=sys.stderr)
    return runs


def add(run_id: str, source: Path = RUNS, published: Path = PUBLISHED) -> Path:
    if not RUN_ID.fullmatch(run_id):
        raise SiteError(f"{run_id}: not a valid run id")
    r = load_run(source / run_id)
    dest = published / run_id
    dest.mkdir(parents=True, exist_ok=True)
    run = r["run"]
    run["spec"].pop("source", None)    # a path on the local machine
    (dest / "run.json").write_text(json.dumps(run, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for f in ("results.json", "report.html"):
        shutil.copyfile(source / run_id / f, dest / f)
    return dest


def start_workflow(repo: Path) -> None:
    p = subprocess.run(["gh", "workflow", "run", WORKFLOW, "--ref", "main"], cwd=repo, capture_output=True, text=True)
    if p.returncode:
        raise SiteError(f"could not start the workflow: {p.stderr.strip()}")


def deploy(repo: Path = REPO, start=start_workflow) -> str:
    """Start the GitHub workflow that builds the site from main and publishes it. Refuses if
    main on GitHub lacks something the local site has, because it would not be published."""
    def git(*args: str) -> str:
        p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
        if p.returncode:
            raise SiteError(f"git {args[0]} failed: {p.stderr.strip()}")
        return p.stdout.strip()

    if git("status", "--porcelain", "--", *SOURCES):
        raise SiteError("commit and push your changes first: the site is built from main on GitHub")
    git("fetch", "--quiet", "origin", "main")
    if git("diff", "--name-only", "FETCH_HEAD", "HEAD", "--", *SOURCES):
        raise SiteError("this checkout and main on GitHub differ; push or pull first")
    start(repo)
    return f"deployment started: {GITHUB}/actions/workflows/{WORKFLOW}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("add").add_argument("run_id", nargs="+")
    sub.add_parser("build")
    sub.add_parser("deploy")
    args = p.parse_args(argv)
    try:
        if args.cmd == "add":
            for run_id in args.run_id:
                print(f"added {add(run_id).relative_to(REPO)}")
            return 0
        runs = build()
        print(f"built {SITE.relative_to(REPO)}: {len(runs)} run(s)")
        if args.cmd == "deploy":
            print(deploy())
    except SiteError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
