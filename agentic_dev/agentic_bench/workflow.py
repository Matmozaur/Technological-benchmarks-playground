"""The deterministic steps of the /bench-run and /bench-qa workflows (docs/ARCHITECTURE.md).

The Claude Code session orchestrates; subagents build and evaluate; these functions
do everything that must be identical for every technology or measured, and never
call a model. Each returns a JSON-serialisable dict for the CLI.
"""
from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import harness as _harness
from . import report as _report
from . import scorecard as _scorecard
from . import compare as _compare
from . import usage as _usage
from . import util
from .config import PROMPTS_DIR, REPO_ROOT, RUBRIC_DIR, get
from .layout import RunLayout, list_runs, new_run_id
from .spec import freeze_spec, load_spec
from .technologies import list_profiles, resolve_technology

AGENT_STATUSES = ("completed", "failed", "stopped", "max_turns")
REQUIRED_FILES = ("README.md", "scripts/build.sh", "scripts/test.sh", "scripts/run.sh")
EFFORTS = ("low", "medium", "high", "xhigh", "max")   # the Agent tool's `effort` values
MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/\[\]-]{0,99}")


class WorkflowError(Exception):
    pass


# ----------------------------------------------------------------- shared pieces
def in_image() -> bool:
    return Path("/.dockerenv").exists() or os.environ.get("AGENTIC_BENCH_IN_IMAGE") == "1"


def environment_notes() -> str:
    if in_image():
        return ("You run inside the disposable `agentic-bench` container as user `agent` with passwordless "
                "`sudo`, so you may install system packages. Other builders run in parallel in the same "
                "container: don't touch their directories or change global state they rely on. Servers you "
                "start for testing must use a free port from the OS, never a fixed one.")
    return ("You run on a developer's machine, in parallel with other agents. Use only the installed "
            "toolchains and per-user package caches; no sudo, no system-wide installs, no global config "
            "changes. If a toolchain is missing, say so in README.md instead of working around it. Servers "
            "you start for testing must use a free port from the OS, never a fixed one, and you stop "
            "every process you start.")


def agent_prompt(workdir: Path, brief: Path) -> str:
    """The fixed task message for every benchmark subagent (identical apart from paths)."""
    return (f"WORKSPACE: {workdir}\nBRIEF: {brief}\n\n"
            "Read BRIEF in full and follow it. Work only inside WORKSPACE. Nobody will answer "
            "questions: decide, note your assumptions and finish.")


def render(template: str, mapping: dict) -> str:
    text = util.render((PROMPTS_DIR / template).read_text(encoding="utf-8"), mapping)
    left = util.unresolved_placeholders(text)
    if left:
        raise WorkflowError(f"{template}: unresolved placeholders {left}")
    return text


def check_delivery(ws: Path) -> list[str]:
    """Hard problems of a delivery (empty list = valid)."""
    return [f"{rel} is missing or empty" for rel in REQUIRED_FILES
            if not (ws / rel).is_file() or (ws / rel).stat().st_size == 0]


def detect_extensions(ws: Path) -> dict:
    def names(sub: str, pattern: str) -> list[str]:
        d = ws / ".claude" / sub
        return sorted(p.parent.name if pattern == "*/SKILL.md" else p.stem for p in d.glob(pattern)) if d.is_dir() else []
    return {"skills": names("skills", "*/SKILL.md"), "agents": names("agents", "*.md"),
            "logged": (ws / "EXTENSIONS.md").is_file()}


def resolve_effort(cfg: dict, section: str, effort: str | None) -> str:
    effort = effort or get(cfg, f"{section}.effort", "medium")
    if effort not in EFFORTS:
        raise WorkflowError(f"effort must be one of {', '.join(EFFORTS)}, got {effort!r}")
    return effort


def clean_model_id(raw: str | None) -> str | None:
    """The exact model ID a subagent reported (its `MODEL_ID: <id>` line), or None when it is
    missing, `unknown` or malformed. Never guessed from the alias."""
    if raw is None:
        return None
    text = raw.strip()
    if text.upper().startswith("MODEL_ID:"):
        text = text[len("MODEL_ID:"):].strip()
    text = text.strip("`'\" ")
    if text.lower() in ("", "unknown", "none", "null", "n/a") or not MODEL_ID_RE.fullmatch(text):
        return None
    return text


def _set_model_id(layout: RunLayout, section: str, tech: str, model_id: str | None) -> None:
    layout.update_run(lambda d: d.setdefault(section, {}).setdefault("model_ids", {}).__setitem__(tech, model_id))


def model_ids(section: dict) -> list[str]:
    """Distinct exact model IDs recorded for a run section (build or qa), sorted."""
    return sorted({m for m in (section.get("model_ids") or {}).values() if m})


def _layout(cfg: dict, run_id: str) -> RunLayout:
    layout = RunLayout(cfg, run_id)
    if not layout.run_json.is_file():
        raise WorkflowError(f"run not found: {run_id} (see `python3 -m agentic_bench list`)")
    return layout


def _techs(layout: RunLayout, only: list[str] | None) -> list[str]:
    ids = layout.tech_ids()
    unknown = [t for t in only or [] if t not in ids]
    if unknown:
        raise WorkflowError(f"not in this run: {', '.join(unknown)} (run has {', '.join(ids)})")
    return only or ids


# ------------------------------------------------------------------------- build
def init_runs(cfg: dict, spec_arg: str, tech_args: list[str], model: str | None = None, run_id: str | None = None,
              effort: str | None = None, repeat: int | None = None) -> dict:
    """`init`: one run, or a series of `repeat` identical runs (`<id>-r1`, `-r2`, ...) for `spread`."""
    repeat = int(get(cfg, "build.repeats", 1)) if repeat is None else repeat
    if repeat < 1:
        raise WorkflowError("repeat must be at least 1")
    if repeat == 1:
        return init_run(cfg, spec_arg, tech_args, model, run_id, effort)
    series = run_id or new_run_id(spec_arg)
    ids = [f"{series}-r{k}" for k in range(1, repeat + 1)]
    taken = [i for i in ids if RunLayout(cfg, i).root.exists()]
    if taken:
        raise WorkflowError(f"run already exists: {', '.join(taken)}")
    runs = [init_run(cfg, spec_arg, tech_args, model, i, effort, series=series) for i in ids]
    return {"series": series, "builder_model": runs[0]["builder_model"], "builder_effort": runs[0]["builder_effort"],
            "max_parallel": runs[0]["max_parallel"],
            "runs": [{"run_id": r["run_id"], "technologies": r["technologies"]} for r in runs]}


def init_run(cfg: dict, spec_arg: str, tech_args: list[str], model: str | None = None,
             run_id: str | None = None, effort: str | None = None, series: str | None = None) -> dict:
    try:
        spec = load_spec(spec_arg)
    except (FileNotFoundError, ValueError) as e:
        raise WorkflowError(str(e)) from e
    if not tech_args:
        raise WorkflowError("give at least one technology")
    techs = [resolve_technology(a) for a in tech_args]
    ids = [t.id for t in techs]
    if len(set(ids)) != len(ids):
        raise WorkflowError(f"duplicate technologies: {ids}")
    model = model or get(cfg, "build.model", "sonnet")
    effort = resolve_effort(cfg, "build", effort)
    layout = RunLayout(cfg, run_id or new_run_id(spec.name))
    if layout.root.exists():
        raise WorkflowError(f"run already exists: {layout.root}")
    if layout.work.exists():
        shutil.rmtree(layout.work)
    layout.root.mkdir(parents=True)
    frozen = freeze_spec(spec, layout.spec_dir)
    util.write_json(layout.run_json, {
        "schema_version": "2.0", "run_id": layout.run_id, "created_at": util.now_iso(),
        **({"series": series} if series else {}), "spec": frozen.to_json(), "technologies": [t.to_json() for t in techs],
        "build": {"model": model, "effort": effort, "status": {t: "running" for t in ids},
                  "model_ids": {t: None for t in ids}}, "qa": {}})
    out = []
    for t in techs:
        ws = layout.workspace(t.id)
        ws.mkdir(parents=True)
        shutil.copy2(frozen.spec_md, ws / "SPEC.md")
        if frozen.assets:
            util.copy_tree(frozen.assets, ws / "spec_assets")
        util.git_init_baseline(ws, "seed")
        brief = layout.build_work(t.id) / "BRIEF.md"
        brief.write_text(render("builder.md", {"TECH_LABEL": t.label, "TECH_HINTS": t.hints.strip(),
                                               "WORKSPACE": ws, "REPO": REPO_ROOT,
                                               "ENVIRONMENT": environment_notes()}), encoding="utf-8")
        out.append({"id": t.id, "label": t.label, "workspace": str(ws), "agent_prompt": agent_prompt(ws, brief)})
    return {"run_id": layout.run_id, "builder_model": model, "builder_effort": effort, "max_parallel": int(get(cfg, "build.max_parallel", 5)),
            "technologies": out}


def record_build(cfg: dict, run_id: str, tech: str, status: str = "completed", tokens: int | None = None,
                 tool_uses: int | None = None, duration_ms: int | None = None, model: str | None = None,
                 model_id: str | None = None) -> dict:
    layout = _layout(cfg, run_id)
    _techs(layout, [tech])
    if status not in AGENT_STATUSES:
        raise WorkflowError(f"status must be one of {', '.join(AGENT_STATUSES)}")
    ws = layout.workspace(tech)
    problems = check_delivery(ws) if ws.is_dir() else ["workspace missing"]
    if ws.is_dir():
        util.git_commit_all(ws, "delivery")
    if status == "max_turns":
        final = "budget_exceeded"
    else:
        final = "succeeded" if status == "completed" and not problems else "failed"
    run_build = layout.load_run().get("build", {})
    exact = clean_model_id(model_id)
    build = {
        "technology": tech, "status": final, "agent_status": status,
        "model": model or run_build.get("model"), "model_id": exact, "effort": run_build.get("effort"),
        "workspace": str(ws), "recorded_at": util.now_iso(),
        "delivery_valid": not problems, "delivery_problems": problems,
        "totals": {"context_tokens": tokens, "tool_calls": tool_uses,
                   "wall_clock_s": round(duration_ms / 1000, 1) if duration_ms else None},
        "usage": _usage.measure(cfg, run_id, tech),
        "artifacts": util.count_loc(ws) if ws.is_dir() else {},
        "extensions": detect_extensions(ws) if ws.is_dir() else {},
    }
    util.write_json(layout.build_json(tech), build)
    layout.set_status("build", tech, final)
    _set_model_id(layout, "build", tech, exact)
    return {"technology": tech, "status": final, "model_id": exact, "delivery_valid": not problems,
            "delivery_problems": problems, "usage": build["usage"] or "no transcript found: tokens and cost stay empty"}


def remeasure(cfg: dict, run_id: str) -> dict:
    """Measure usage, cost and lines of code of recorded builds again (after a fix to the
    helper or to [prices]). A build whose transcript or workspace is gone keeps its old value."""
    layout = _layout(cfg, run_id)
    rows = []
    for tech in layout.tech_ids():
        build = util.read_json(layout.build_json(tech))
        if not build:
            continue
        old_loc = (build.get("artifacts") or {}).get("loc_total")
        usage, ws = _usage.measure(cfg, run_id, tech), layout.workspace(tech)
        if usage:
            build["usage"] = usage
        if (ws / ".git").exists():
            build["artifacts"] = util.count_loc(ws)
        totals = build.setdefault("totals", {})
        if "total_tokens" in totals:    # its name before 2026-12-27
            build["totals"] = {"context_tokens": totals.pop("total_tokens"), **totals}
        build["remeasured_at"] = util.now_iso()
        util.write_json(layout.build_json(tech), build)
        rows.append({"technology": tech, "usage": usage, "loc_before": old_loc,
                     "loc": (build.get("artifacts") or {}).get("loc_total")})
    return {"run_id": run_id, "technologies": rows, "next": f"finalize {run_id}"}


# ---------------------------------------------------------------------------- QA
HIDDEN_NOTE = """## Implied requirements

`harness/HIDDEN.md` lists requirements that the builder was never shown but that
follow from `SPEC.md`. Grade them like written ones (shared tests tagged `implied`).
Judge the build by what it does, never by whether it mentions them.

"""
OPEN_NOTE = """## This spec leaves the interface to the builder: you work in two turns

The shared suites can't know this build's API, so they reach it through an adapter.

**Turn 1, now: only the adapter.** Copy `harness/adapter_template.py` to
`{qa}/adapter.py` and fill it in, following the rules at its top. Work from the
build's README first, as a client developer would, and note every gap or
contradiction for your API review. Check it with
`bash harness/run_acceptance.sh subject "$(mktemp -d)"`: for each failure decide
whether the adapter or the build is wrong, and fix only the adapter. Don't run the
stress workload and don't start grading. End the turn with the single line `ADAPTER READY`.

**Turn 2, when you are told the results are in:** the official results are in
`harness_results/`, measured one build at a time. Now do everything under "What to
do" below and finish as described there. Don't change `adapter.py` any more; if you
find a mistake in it, say so in `QA_REPORT.md`.

The API is part of what you grade: see "API design" in `RUBRIC.md`.

"""


def refresh_harness(layout) -> str:
    """Re-copy the QA-only harness/ of the run's spec from specs/ (to fix a harness bug after
    the builds). Refused when SPEC.md changed: the builders' input must stay identical."""
    run = layout.load_run()
    name = run["spec"]["name"]
    try:
        current = load_spec(name)
    except (FileNotFoundError, ValueError) as e:
        raise WorkflowError(f"cannot refresh the harness: {e}") from e
    frozen_md = (layout.spec_dir / "SPEC.md").read_bytes()
    if (current.dir / "SPEC.md").read_bytes() != frozen_md:
        raise WorkflowError(f"cannot refresh the harness: specs/{name}/SPEC.md changed since the builds; "
                            "start a new run instead")
    dest = layout.spec_dir / "harness"
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(current.dir / "harness", dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    when = util.now_iso()
    layout.update_run(lambda d: d.setdefault("harness_refreshed", []).append(when))
    return f"harness refreshed from specs/{name}/harness at {when} (SPEC.md unchanged)"


def qa_prepare(cfg: dict, run_id: str, model: str | None = None, only: list[str] | None = None,
               refresh: bool = False, effort: str | None = None) -> dict:
    """Clean rebuild + shared harness for every technology (sequential, so perf numbers
    never compete), then seed each evaluator's WORKDIR and BRIEF. ``refresh`` first
    re-copies the QA-only harness from specs/ (see :func:`refresh_harness`)."""
    layout = _layout(cfg, run_id)
    techs = _techs(layout, only)
    notes = [refresh_harness(layout)] if refresh else []
    run = layout.load_run()
    model = model or get(cfg, "qa.model", "opus")
    effort = resolve_effort(cfg, "qa", effort)
    warnings = list(notes)
    if model == run.get("build", {}).get("model"):
        warnings.append("QA model equals the builder model: expect some self-preference bias")
    def start(d: dict) -> None:
        d["qa"].update(model=model, effort=effort, started_at=util.now_iso())
        d["qa"].setdefault("model_ids", {}).update({t: None for t in techs})
    layout.update_run(start)
    rubric = _compare.load_rubric(cfg)
    names = {c["id"]: c for c in rubric["category"]}
    categories = "\n".join(f"- `{c}`: **{names[c]['name']}**. {names[c]['summary']}"
                           for c in _scorecard.qa_categories(rubric))
    labels = {t["id"]: t.get("label", t["id"]) for t in run["technologies"]}
    out = []
    for tech in techs:
        layout.set_status("qa", tech, "harness")
        summary = _harness.run_harness(cfg, layout, tech, layout.spec_dir / "harness")
        qa = layout.qa_work(tech)
        for stale in ("scorecard.json", "QA_REPORT.md", "evidence", "adapter.py"):
            p = qa / stale
            shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
        shutil.copy2(layout.spec_dir / "SPEC.md", qa / "SPEC.md")
        shutil.copy2(RUBRIC_DIR / "RUBRIC.md", qa / "RUBRIC.md")
        util.write_json(qa / "build_metrics.json", util.read_json(layout.build_json(tech), {}))
        brief = qa / "BRIEF.md"
        pending = _harness.is_open(layout.spec_dir / "harness") and _compare.harness_ok(summary)
        notes_md = (HIDDEN_NOTE if (layout.spec_dir / "harness" / "HIDDEN.md").is_file() else "") \
            + (OPEN_NOTE.replace("{qa}", str(qa)) if pending else "")
        brief.write_text(render("qa.md", {"TECH_LABEL": labels[tech], "WORKSPACE": qa, "CATEGORIES": categories,
                                          "SPEC_NOTES": notes_md,
                                          "HARNESS_SUMMARY": _harness.summary_text(summary)}), encoding="utf-8")
        layout.set_status("qa", tech, "needs_adapter" if pending else "evaluating")
        acc = summary["acceptance"]
        out.append({"id": tech, "clean_rebuild": _compare.harness_ok(summary),
                    "needs_adapter": pending,
                    "acceptance": None if pending else f"{acc.get('passed', 0)}/{acc.get('total', 0)}",
                    "agent_prompt": agent_prompt(qa, brief)})
    return {"run_id": run_id, "qa_model": model, "qa_effort": effort, "max_parallel": int(get(cfg, "qa.max_parallel", 4)),
            "adapter_max_parallel": int(get(cfg, "qa.adapter_max_parallel", 4)),
            "warnings": warnings, "technologies": out}


def qa_harness(cfg: dict, run_id: str, only: list[str] | None = None, refresh: bool = False) -> dict:
    """For a spec with an open interface: the shared suites through each evaluator's adapter.py,
    sequentially. Returns the message that starts each evaluator's second turn. On a build that
    is already graded it only measures again: the grade and its status stay. ``refresh`` as in
    :func:`qa_prepare`."""
    layout = _layout(cfg, run_id)
    techs = _techs(layout, only)
    if refresh:
        refresh_harness(layout)
    statuses = layout.load_run().get("qa", {}).get("status", {})
    src = layout.spec_dir / "harness"
    if not _harness.is_open(src):
        raise WorkflowError("this spec has a fixed interface: qa-prepare already ran the shared suites")
    out = []
    for tech in techs:
        qa = layout.qa_work(tech)
        before = util.read_json(qa / "harness_results" / "summary.json")
        if before is None:
            raise WorkflowError(f"{tech}: run qa-prepare first")
        if not _compare.harness_ok(before):
            continue        # nothing to run; its evaluator grades in one turn
        problem = _adapter_problem(qa / "adapter.py")
        if problem:
            out.append({"id": tech, "ok": False, "message": f"{qa / 'adapter.py'}: {problem}\nFix only the "
                        "adapter, check it as your brief says and end with `ADAPTER READY`."})
            continue
        layout.set_status("qa", tech, "harness")
        graded = layout.scorecard(tech).is_file() and statuses.get(tech) not in (None, "needs_adapter", "harness", "evaluating")
        summary = _harness.run_adapted(cfg, layout, tech, src)
        layout.set_status("qa", tech, statuses[tech] if graded else "evaluating")
        acc = summary["acceptance"]
        out.append({"id": tech, "ok": True, "acceptance": f"{acc.get('passed', 0)}/{acc.get('total', 0)}",
                    "message": "The official results are in harness_results/:\n"
                               f"{_harness.summary_text(summary)}\nThis is turn 2: grade the build as your brief says."})
    return {"run_id": run_id, "max_parallel": int(get(cfg, "qa.max_parallel", 4)), "technologies": out}


def _adapter_problem(path: Path) -> str | None:
    if not path.is_file():
        return "missing"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, ValueError) as e:
        return f"not valid Python: {e}"
    if not any(isinstance(n, ast.ClassDef) and n.name == "Adapter" for n in tree.body):
        return "defines no class `Adapter`"
    return None


def qa_record(cfg: dict, run_id: str, tech: str, status: str = "completed", tokens: int | None = None,
              tool_uses: int | None = None, duration_ms: int | None = None, model_id: str | None = None) -> dict:
    layout = _layout(cfg, run_id)
    _techs(layout, [tech])
    qa, out = layout.qa_work(tech), layout.qa_out(tech)
    card = util.read_json(qa / "scorecard.json")
    errors = _scorecard.validate(card, tech, _compare.load_rubric(cfg)) if card is not None \
        else ["scorecard.json is missing or not valid JSON"]
    out.mkdir(parents=True, exist_ok=True)
    for name in ("scorecard.json", "QA_REPORT.md"):
        (out / name).unlink(missing_ok=True)
        if (qa / name).is_file():
            shutil.copy2(qa / name, out / name)
    if (qa / "evidence").is_dir():
        shutil.rmtree(out / "evidence", ignore_errors=True)
        util.copy_tree(qa / "evidence", out / "evidence")
    run_qa = layout.load_run().get("qa", {})
    exact = clean_model_id(model_id)
    util.write_json(out / "qa.json", {
        "technology": tech, "model": run_qa.get("model"), "model_id": exact, "effort": run_qa.get("effort"),
        "agent_status": status,
        "totals": {"total_tokens": tokens, "tool_calls": tool_uses,
                   "wall_clock_s": round(duration_ms / 1000, 1) if duration_ms else None},
        "scorecard_valid": not errors, "scorecard_errors": errors, "recorded_at": util.now_iso()})
    layout.set_status("qa", tech, "succeeded" if not errors else "invalid_scorecard")
    _set_model_id(layout, "qa", tech, exact)
    result = {"technology": tech, "ok": not errors, "errors": errors, "model_id": exact}
    if errors:
        result["repair_message"] = (
            f"Your {qa / 'scorecard.json'} is not valid:\n" + "\n".join(f"- {e}" for e in errors)
            + "\nFix only these problems (run the bench-qa-scorecard validator), keep your scores and "
              "findings unless they were the problem, then finish.")
    return result


def finalize(cfg: dict, run_id: str) -> dict:
    """results.json (every metric, compared on its own), report.md, report.html, charts/*.svg."""
    layout = _layout(cfg, run_id)
    rubric = _compare.load_rubric(cfg)
    data = _compare.gather(layout)
    for t, d in data.items():   # an invalid scorecard counts as no QA judgement
        if d["scorecard"] is not None and _scorecard.validate(d["scorecard"], t, rubric):
            d["scorecard"] = None
    results = _compare.compute(rubric, data)
    again = [t for t, d in data.items() if d["scorecard"] is not None and str((d["harness"] or {}).get("finished_at") or "")
             > str((util.read_json(layout.qa_out(t) / "qa.json") or {}).get("recorded_at") or "9")]
    if again:
        results["warnings"].append(f"{', '.join(again)}: tests and performance were measured again after grading; the QA "
                                   "scores and comments refer to the earlier measurement")
    run = layout.load_run()
    b, q = run.get("build", {}), run.get("qa", {})
    results = {"run_id": run_id, "spec": run["spec"]["name"],
               "builder_model": b.get("model"), "builder_effort": b.get("effort"),
               "builder_model_ids": b.get("model_ids") or {},
               "qa_model": q.get("model"), "qa_effort": q.get("effort"), "qa_model_ids": q.get("model_ids") or {},
               "harness_sha256": sorted({s for d in data.values() if (s := (d["harness"] or {}).get("harness_sha256"))}),
               "computed_at": util.now_iso(), **results}
    util.write_json(layout.results_json, results)
    chart_files = _report.write(layout, results, {t: d["scorecard"] for t, d in data.items()}, rubric)
    best = {m["name"]: m["best"] for m in results["metrics"]
            if m["best"] and len(m["best"]) < len(results["technologies"])}
    return {"run_id": run_id, "best_per_metric": best, "warnings": results["warnings"],
            "results": str(layout.results_json), "report": str(layout.report_md),
            "report_html": str(layout.report_html), "charts": chart_files}


# ------------------------------------------------------------------------- misc
def status(cfg: dict, run_id: str) -> dict:
    layout = _layout(cfg, run_id)
    run = layout.load_run()
    rows = []
    for t in layout.tech_ids():
        b = util.read_json(layout.build_json(t)) or {}
        h = util.read_json(layout.harness_results(t) / "summary.json") or {}
        acc = h.get("acceptance") or {}
        rows.append({"technology": t, "build": run["build"].get("status", {}).get(t),
                     "delivery_valid": b.get("delivery_valid"), "tokens": (b.get("usage") or {}).get("total"),
                     "cost_usd": (b.get("usage") or {}).get("cost_usd"),
                     "acceptance": f"{acc.get('passed')}/{acc.get('total')}" if acc.get("total") else None,
                     "qa": run.get("qa", {}).get("status", {}).get(t),
                     "builder_model_id": (run["build"].get("model_ids") or {}).get(t),
                     "qa_model_id": (run.get("qa", {}).get("model_ids") or {}).get(t)})
    return {"run_id": run_id, "spec": run["spec"]["name"], "builder_model": run["build"].get("model"),
            "builder_effort": run["build"].get("effort"), "qa_model": run.get("qa", {}).get("model"),
            "qa_effort": run.get("qa", {}).get("effort"), "technologies": rows,
            "report": str(layout.report_html) if layout.report_html.exists() else None}


def list_all(cfg: dict) -> dict:
    runs = []
    for rid in list_runs(cfg):
        run = util.read_json(RunLayout(cfg, rid).run_json) or {}
        runs.append({"run_id": rid, **({"series": run["series"]} if run.get("series") else {}), "spec": (run.get("spec") or {}).get("name"),
                     "technologies": [t["id"] for t in run.get("technologies", [])],
                     "reported": RunLayout(cfg, rid).results_json.exists()})
    return {"runs": runs}


def doctor(cfg: dict) -> dict:
    def check(cmd: str) -> tuple[bool, str]:
        try:
            r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return False, "timed out"
        text = (r.stdout.strip() or r.stderr.strip()).splitlines()
        return r.returncode == 0, (text[0][:100] if text else "")
    checks = [{"name": "python >= 3.11", "ok": sys.version_info >= (3, 11), "detail": sys.version.split()[0]},
              {"name": "git", "ok": shutil.which("git") is not None, "detail": shutil.which("git") or "missing"},
              {"name": "inside the agentic-bench image", "ok": True, "detail": "yes" if in_image() else
               "no (builders use this machine's toolchains; `make shell` is recommended)"},
              {"name": "repository", "ok": (REPO_ROOT / ".claude" / "agents" / "bench-builder.md").is_file(),
               "detail": str(REPO_ROOT)}]
    for t in list_profiles():
        if t.check:
            ok, detail = check(t.check)
            checks.append({"name": f"toolchain {t.id}", "ok": ok, "detail": detail})
    return {"ok": all(c["ok"] for c in checks if not c["name"].startswith("toolchain")), "checks": checks}
