"""Deterministic steps of the Claude Code workflow (docs/ARCHITECTURE.md).

The workflow itself runs in a Claude Code session: the /bench-run and /bench-qa
skills start the benchmark subagents. Everything that must be identical for every
technology, or measured rather than judged, happens here instead and is called by
those skills through `python3 -m agentic_bench <command>`:

    init_run()            freeze the spec, seed one workspace + brief per technology
    record_build()        delivery check, LOC, extensions, subagent usage -> build.json
    prepare_plan()        QA phase A brief (or adopt the harness the spec ships)
    finish_plan()         check the harness, refresh harness_lib
    run_harness()         phase B0: clean rebuild + shared harness per technology
    prepare_eval()        QA phase B brief per technology
    finish_eval()         scorecard validation, probe diff, QA usage -> qa.json
    prepare_calibration() QA phase C brief
    finish_calibration()  sanitize calibration.json
    finalize()            scores.json + report

Each function returns a JSON-able dict, which the CLI prints for the skill to read.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from . import config as _config
from . import delivery_rules
from . import harness as _harness
from . import scorecard as _scorecard
from . import scoring as _scoring
from . import util
from .config import get
from .layout import RunLayout, new_run_id
from .sandbox import environment_notes, open_sandbox, resolve_mode
from .spec import freeze_spec, load_spec
from .technologies import Technology, resolve_technology, technology_from_json

SCHEMA_VERSION = "2.0"
PROMPTS_DIR: Path = _config.PROMPTS_DIR
AGENT_STATUSES = ("completed", "failed", "stopped", "max_turns", "error")


class WorkflowError(RuntimeError):
    pass


# ----------------------------------------------------------------- templates
def render(names: list[str], mapping: dict[str, Any]) -> str:
    """Concatenate and render prompt templates; refuse leftover placeholders."""
    parts = []
    for name in names:
        path = Path(PROMPTS_DIR) / name
        if not path.is_file():
            raise WorkflowError(f"prompt template missing: {path}")
        parts.append(util.render_file(path, mapping).strip())
    text = "\n\n---\n\n".join(parts) + "\n"
    left = util.unresolved_placeholders(text)
    if left:
        raise WorkflowError(f"{', '.join(names)}: unresolved placeholders {', '.join(left)}")
    return text


def agent_prompt(role_line: str, workdir: Path, brief: Path) -> str:
    """The message the orchestrating session passes to a subagent (identical shape for all)."""
    return (
        f"{role_line}\n\n"
        f"WORKSPACE: {workdir}\n"
        f"BRIEF: {brief}\n"
        f"REPO: {_config.REPO_ROOT}\n\n"
        "Read the brief completely before doing anything else, then follow it exactly. Every "
        "relative path in the brief is relative to WORKSPACE: start Bash commands with "
        f"`cd {workdir} && ...` and give file tools absolute paths. You work alone and "
        "unattended: nobody will answer questions. When you are done, reply with the short "
        "summary the brief asks for."
    )


def _copy(src: Path, dst: Path) -> bool:
    if src.is_dir():
        util.copy_tree(src, dst, ignore_any={"__pycache__"})
        return True
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return True
    return False


def _reset(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _layout(cfg: dict, run_id: str) -> RunLayout:
    layout = RunLayout(cfg, run_id)
    if not layout.run_json.is_file():
        raise WorkflowError(f"run not found: {layout.root}")
    return layout


def _techs(layout: RunLayout, only: list[str] | None = None) -> list[Technology]:
    out = [technology_from_json(e) for e in layout.technologies()]
    if only:
        wanted = set(only)
        out = [t for t in out if t.id in wanted]
        missing = wanted - {t.id for t in out}
        if missing:
            raise WorkflowError(f"not in this run: {', '.join(sorted(missing))}")
    return out


def _requirement_ids(layout: RunLayout) -> list[str]:
    reqs = (layout.load_run().get("spec") or {}).get("requirements") or []
    return [r["id"] for r in reqs if isinstance(r, dict) and r.get("id")]


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ===================================================================== build
def init_run(cfg: dict, spec_arg: str, tech_args: list[str], *, model: str | None = None,
             run_id: str | None = None) -> dict:
    """Create runs/<id>/: frozen spec, run.json, and per technology a seeded
    workspace plus BRIEF.md (rendered from the same templates for everyone)."""
    spec = load_spec(spec_arg)
    techs: list[Technology] = []
    for arg in tech_args or []:
        t = resolve_technology(arg)
        if t.id not in {x.id for x in techs}:
            techs.append(t)
    if not techs:
        raise WorkflowError("no technologies given")
    run_id = run_id or new_run_id(spec.name)
    if util.slugify(run_id) != run_id:
        raise WorkflowError(f"invalid run id {run_id!r} (allowed: lowercase a-z 0-9 . _ -)")
    layout = RunLayout(cfg, run_id)
    if layout.root.exists():
        raise WorkflowError(f"run directory already exists: {layout.root}")
    if layout.work_root().exists():
        shutil.rmtree(layout.work_root())          # leftovers of a deleted run
    layout.root.mkdir(parents=True)
    freeze_spec(spec, layout.spec_dir)
    model = model or str(get(cfg, "build.model", "opus"))
    layout.save_run({
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "created_at": util.now_iso(),
        "spec": spec.to_json(),
        "technologies": [t.to_json() for t in techs],
        "build": {"model": model, "status": {t.id: "pending" for t in techs}},
    })
    out = []
    for t in techs:
        out.append(_seed_build(layout, t))
    return {"run_id": run_id, "run_dir": str(layout.root), "work_dir": str(layout.work_root()),
            "builder_model": model,
            "max_parallel": int(get(cfg, "build.max_parallel", 5)), "technologies": out}


def _seed_build(layout: RunLayout, tech: Technology) -> dict:
    bdir = layout.work_root() / "builds" / tech.id
    ws = layout.build_workspace(tech.id)
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True)
    _copy(layout.spec_dir / "SPEC.md", ws / "SPEC.md")
    _copy(layout.spec_dir / "assets", ws / "spec_assets")
    for forbidden in ("qa_notes.md", "harness"):
        if (ws / forbidden).exists():
            raise WorkflowError(f"information barrier violated: {forbidden} in a builder workspace")
    util.git_init_baseline(ws, "seed")
    brief = bdir / "BRIEF.md"
    brief.write_text(render(
        ["builder_rules.md", "builder_prepare.md", "builder_build.md"],
        {"TECH_ID": tech.id, "TECH_LABEL": tech.label, "TECH_HINTS": tech.hints.strip()
         or "No technology-specific notes.", "RUN_ID": layout.run_id,
         "SANDBOX_NOTES": environment_notes(ws)}), encoding="utf-8")
    return {"id": tech.id, "label": tech.label, "workspace": str(ws), "brief": str(brief),
            "agent_prompt": agent_prompt(
                f"You are the builder for technology `{tech.id}` ({tech.label}) in benchmark run "
                f"`{layout.run_id}`.", ws, brief)}


def check_delivery(workspace: Path) -> tuple[list[str], list[str]]:
    """(hard problems, warnings): the same rules the builder's stop gate applies."""
    res = delivery_rules.check_workspace(Path(workspace))
    soft = list(getattr(res, "soft_problems", []) or [])
    hard = [p for p in res.problems if p not in soft]
    return hard, soft + list(res.warnings)


def detect_extensions(workspace: Path) -> dict:
    """Tooling the builder added to itself, from its workspace and delivery.json."""
    ws = Path(workspace)
    skills_dir, agents_dir = ws / ".claude" / "skills", ws / ".claude" / "agents"
    skills = sorted(p.name for p in skills_dir.iterdir() if p.is_dir()) if skills_dir.is_dir() else []
    agents = sorted({p.stem for p in agents_dir.rglob("*.md")}) if agents_dir.is_dir() else []
    mcp = util.read_json(ws / ".mcp.json", {}) or {}
    servers = mcp.get("mcpServers") if isinstance(mcp, dict) else None
    delivery = util.read_json(ws / "delivery.json", {}) or {}
    declared = delivery.get("extensions_used") if isinstance(delivery, dict) else None
    return {"skills_added": skills, "agents_added": agents,
            "mcp_servers": sorted(servers) if isinstance(servers, dict) else [],
            "plugins_enabled": [], "declared": [str(x) for x in declared or []][:50]}


def record_build(cfg: dict, run_id: str, tech: str, *, agent_status: str,
                 total_tokens: float | None = None, tool_uses: float | None = None,
                 duration_s: float | None = None, model: str | None = None,
                 note: str = "") -> dict:
    """Write builds/<tech>/build.json after the builder subagent finished.

    Usage numbers come from the subagent's completion notice (total tokens, tool
    uses, duration), as the orchestrating session reports them."""
    layout = _layout(cfg, run_id)
    if tech not in {t["id"] for t in layout.technologies()}:
        raise WorkflowError(f"{tech} is not part of run {run_id}")
    if agent_status not in AGENT_STATUSES:
        raise WorkflowError(f"agent status must be one of {', '.join(AGENT_STATUSES)}")
    ws = layout.build_workspace(tech)
    hard, warnings = check_delivery(ws) if ws.is_dir() else ([f"workspace {ws} missing"], [])
    if agent_status == "completed":
        status = "succeeded" if not hard else "failed"
    else:
        status = {"max_turns": "budget_exceeded"}.get(agent_status, "failed")
    run = layout.load_run()
    data = {
        "schema_version": SCHEMA_VERSION,
        "technology": tech,
        "status": status,
        "agent_status": agent_status,
        "model": model or (run.get("build") or {}).get("model"),
        "workspace": str(ws),
        "recorded_at": util.now_iso(),
        "totals": {
            "total_tokens": _num(total_tokens),
            "tool_calls": _num(tool_uses),
            "wall_clock_s": _num(duration_s),
            "num_turns": None,
            "total_cost_usd": None,
        },
        "delivery_valid": not hard,
        "delivery_problems": hard,
        "delivery_warnings": warnings,
        "artifacts": util.count_loc(ws) if ws.is_dir() else {},
        "extensions": detect_extensions(ws) if ws.is_dir() else {},
        "note": note,
    }
    util.write_json(layout.build_json(tech), data)
    layout.set_status("build", tech, status)
    return {"technology": tech, "status": status, "delivery_valid": not hard,
            "delivery_problems": hard, "warnings": len(warnings), "build_json": str(layout.build_json(tech))}


# ======================================================================== QA
def _mapping_qa(cfg: dict, layout: RunLayout) -> dict:
    rubric = _scoring.load_rubric(cfg)
    return {"RUN_ID": layout.run_id, "CATEGORIES": _scoring.categories_markdown(rubric),
            "REQUIREMENT_IDS": ", ".join(_requirement_ids(layout)),
            "SPEC_NAME": (layout.load_run().get("spec") or {}).get("name", "")}


def extract_change_request(qa_notes: str) -> str | None:
    """The `## Change request ...` section of qa_notes.md, if any."""
    lines = qa_notes.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+.*change request", line, re.IGNORECASE)
        if not m:
            continue
        level, body = len(m.group(1)), []
        for nxt in lines[i + 1:]:
            h = re.match(r"^(#{1,6})\s", nxt)
            if h and len(h.group(1)) <= level:
                break
            body.append(nxt)
        if "\n".join(body).strip():
            return "\n".join(body).strip()
    return None


def _plan_ready(layout: RunLayout) -> bool:
    return (layout.qa_plan_out() / "harness" / "run_acceptance.sh").is_file()


def prepare_plan(cfg: dict, run_id: str, *, regenerate: bool = False) -> dict:
    """Phase A. If the spec ships a harness (and not `regenerate`), adopt it and
    return needed=False; otherwise seed qa/plan/ and return the planner's brief."""
    layout = _layout(cfg, run_id)
    out, spec = layout.qa_plan_out(), layout.spec_dir
    work = layout.qa_plan_work()
    if (spec / "harness").is_dir() and not regenerate:
        out.mkdir(parents=True, exist_ok=True)
        _harness.prepare_harness_dir(spec / "harness", out / "harness")
        if not _copy(spec / "TEST_PLAN.md", out / "TEST_PLAN.md"):
            hm = spec / "harness" / "HARNESS.md"
            body = hm.read_text(encoding="utf-8") if hm.is_file() else "See harness/."
            (out / "TEST_PLAN.md").write_text("# Test plan\n\nThe harness ships with the spec "
                                              "(QA phase A skipped).\n\n" + body + "\n", encoding="utf-8")
        _ensure_change_request(layout)
        layout.set_status("qa", "plan", "skipped")
        return {"needed": False, "reason": "the spec ships its own harness", "dir": str(out),
                "ready": _plan_ready(layout)}
    if out.exists():
        shutil.rmtree(out)
    _reset(work)
    _copy(spec / "SPEC.md", work / "SPEC.md")
    _copy(spec / "qa_notes.md", work / "qa_notes.md")
    _copy(spec / "assets", work / "spec_assets")
    _harness.prepare_harness_dir(work / "harness", work / "harness")
    mapping = {**_mapping_qa(cfg, layout), "SANDBOX_NOTES": environment_notes(work),
               "HAS_QA_NOTES": "yes" if (spec / "qa_notes.md").is_file() else "no"}
    brief = work / "BRIEF.md"
    brief.write_text(render(["qa_plan_rules.md", "qa_plan.md"], mapping), encoding="utf-8")
    layout.set_status("qa", "plan", "running")
    return {"needed": True, "dir": str(work), "brief": str(brief), "agent_prompt": agent_prompt(
        f"You are the QA harness author for benchmark run `{run_id}`. You never see an implementation.",
        work, brief)}


def _ensure_change_request(layout: RunLayout) -> None:
    out, spec = layout.qa_plan_out(), layout.spec_dir
    if (out / "CHANGE_REQUEST.md").exists():
        return
    if _copy(spec / "CHANGE_REQUEST.md", out / "CHANGE_REQUEST.md"):
        return
    notes = spec / "qa_notes.md"
    cr = extract_change_request(notes.read_text(encoding="utf-8")) if notes.is_file() else None
    (out / "CHANGE_REQUEST.md").write_text("# Change request (extensibility probe)\n\n" + (cr or (
        "No change request was provided with the spec. Choose one small, realistic feature "
        "consistent with SPEC.md, describe it in QA_REPORT.md and attempt it in probe/.")) + "\n",
        encoding="utf-8")


def finish_plan(cfg: dict, run_id: str) -> dict:
    layout = _layout(cfg, run_id)
    out, work = layout.qa_plan_out(), layout.qa_plan_work()
    out.mkdir(parents=True, exist_ok=True)
    if (work / "harness").is_dir():
        _harness.prepare_harness_dir(work / "harness", out / "harness")   # fresh harness_lib, too
    for name in ("TEST_PLAN.md", "CHANGE_REQUEST.md"):
        _copy(work / name, out / name)
    _ensure_change_request(layout)
    ok = _plan_ready(layout)
    problems = [] if ok else ["qa/plan/harness/run_acceptance.sh is missing"]
    for name in ("TEST_PLAN.md", "harness/run_perf.sh"):
        if not (out / name).is_file():
            problems.append(f"qa/plan/{name} is missing")
    layout.set_status("qa", "plan", "succeeded" if ok else "failed")
    return {"ok": ok, "problems": problems}


def run_harness(cfg: dict, run_id: str, techs: list[str] | None = None) -> dict:
    """Phase B0, sequentially (so performance numbers never compete): copy each
    delivery to qa/<tech>/subject (+ probe), run its setup/build/test scripts in a
    fresh sandbox, then the shared acceptance and perf suites."""
    layout = _layout(cfg, run_id)
    if not _plan_ready(layout):
        raise WorkflowError("no shared harness yet: run the plan step first")
    mode = resolve_mode(cfg)
    results = {}
    for t in _techs(layout, techs):
        if not layout.build_json(t.id).is_file():
            results[t.id] = {"skipped": "no build.json (record the build first)"}
            continue
        qdir = layout.qa_tech_work(t.id)
        qdir.mkdir(parents=True, exist_ok=True)
        try:
            with open_sandbox(cfg, name=f"abench-{run_id}-harness-{t.id}", workdir=qdir,
                              log_path=qdir / "sandbox.log", tech_setup=t.setup or "") as sb:
                summary = _harness.run_harness(cfg, layout, t.id, sb, qdir)
        except Exception as exc:  # noqa: BLE001 - one technology never stops the others
            summary = {"error": f"harness sandbox failed: {exc}"}
            util.write_json(qdir / "harness_results" / "summary.json", summary)
        if layout.harness_results(t.id).exists():
            shutil.rmtree(layout.harness_results(t.id))
        _copy(qdir / "harness_results", layout.harness_results(t.id))
        acc = summary.get("acceptance") or {}
        results[t.id] = {"mode": mode, "clean_build": _scoring.clean_build_ok(summary),
                         "acceptance": f"{acc.get('passed', 0)}/{acc.get('total', 0)}",
                         "perf_metrics": (summary.get("perf") or {}).get("metrics", 0),
                         "error": summary.get("error")}
        layout.set_status("qa", f"harness:{t.id}", "succeeded" if not summary.get("error") else "failed")
    return {"mode": mode, "results": results}


def prepare_eval(cfg: dict, run_id: str, tech: str) -> dict:
    """Phase B brief for one technology. Requires the harness results (B0)."""
    layout = _layout(cfg, run_id)
    t = _techs(layout, [tech])[0]
    q = layout.qa_tech_work(tech)
    summary = util.read_json(layout.harness_results(tech) / "summary.json")
    if summary is None:
        raise WorkflowError(f"no harness results for {tech}: run the harness step first")
    for stale in ("scorecard.json", "QA_REPORT.md", "evidence", "probe_diff.json", "qa.json"):
        p = q / stale
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
    spec = layout.spec_dir
    _copy(spec / "SPEC.md", q / "SPEC.md")
    _copy(spec / "qa_notes.md", q / "qa_notes.md")
    _copy(spec / "assets", q / "spec_assets")
    for name in ("TEST_PLAN.md", "CHANGE_REQUEST.md"):
        _copy(layout.qa_plan_out() / name, q / name)
    _copy(layout.build_json(tech), q / "build_metrics.json")
    for name in ("RUBRIC.md", "scorecard.schema.json"):
        _copy(_config.RUBRIC_DIR / name, q / "rubric" / name)
    (q / "evidence").mkdir(parents=True, exist_ok=True)
    mapping = {**_mapping_qa(cfg, layout), "TECH_ID": tech, "TECH_LABEL": t.label,
               "SANDBOX_NOTES": environment_notes(q), "HARNESS_SUMMARY": _harness.summary_text(summary)}
    brief = q / "BRIEF.md"
    brief.write_text(render(["qa_evaluate_rules.md", "qa_evaluate.md"], mapping), encoding="utf-8")
    layout.set_status("qa", tech, "running")
    return {"technology": tech, "dir": str(q), "brief": str(brief), "agent_prompt": agent_prompt(
        f"You are the QA evaluator for technology `{tech}` ({t.label}) in benchmark run `{run_id}`.",
        q, brief)}


def _validate_card(cfg: dict, layout: RunLayout, tech: str) -> tuple[Any, list[str]]:
    card = util.read_json(layout.scorecard(tech))
    if card is None:
        return None, ["scorecard.json is missing or is not valid JSON"]
    rubric = _scoring.load_rubric(cfg)
    return card, _scorecard.validate(card, _requirement_ids(layout),
                                     [c["id"] for c in _scoring.qa_categories(rubric)],
                                     all_category_ids=[c["id"] for c in rubric["categories"]],
                                     technology=tech)


def finish_eval(cfg: dict, run_id: str, tech: str, *, agent_status: str = "completed",
                total_tokens: float | None = None, tool_uses: float | None = None,
                duration_s: float | None = None, model: str | None = None, attempt: int = 0) -> dict:
    """Validate the scorecard, measure the probe diff, record QA usage. When the
    scorecard is invalid, also return the repair message for the evaluator."""
    layout = _layout(cfg, run_id)
    q, out = layout.qa_tech_work(tech), layout.qa_tech_out(tech)
    out.mkdir(parents=True, exist_ok=True)
    if (q / "probe").is_dir():
        try:
            util.write_json(out / "probe_diff.json", util.git_diff_stats(q / "probe"))
        except Exception as exc:  # noqa: BLE001 - informational
            util.log(f"warning: probe diff failed: {exc}", tech)
    for name in ("scorecard.json", "QA_REPORT.md", "evidence"):
        dst = out / name
        if dst.is_dir():
            shutil.rmtree(dst)
        elif dst.exists():
            dst.unlink()
        _copy(q / name, dst)
    _, errors = _validate_card(cfg, layout, tech)
    util.write_json(out / "qa.json", {"technology": tech, "model": model, "agent_status": agent_status,
                                    "attempt": attempt, "total_tokens": _num(total_tokens),
                                    "tool_uses": _num(tool_uses), "duration_s": _num(duration_s),
                                    "scorecard_errors": errors, "recorded_at": util.now_iso()})
    attempts = int(get(cfg, "qa.repair_attempts", 2))
    status = "succeeded" if not errors else ("needs_repair" if attempt < attempts else "failed")
    layout.set_status("qa", tech, status)
    result: dict[str, Any] = {"technology": tech, "status": status, "errors": errors}
    if errors and attempt < attempts:
        result["repair_message"] = render(["qa_repair.md"], {"ERRORS": "\n".join(f"- {e}" for e in errors)})
    return result


def _valid_scorecards(cfg: dict, layout: RunLayout) -> list[str]:
    return [t.id for t in _techs(layout) if not _validate_card(cfg, layout, t.id)[1]]


def prepare_calibration(cfg: dict, run_id: str) -> dict:
    layout = _layout(cfg, run_id)
    if not get(cfg, "qa.run_calibration", True):
        layout.set_status("qa", "calibration", "skipped")
        return {"needed": False, "reason": "qa.run_calibration is false"}
    techs = _valid_scorecards(cfg, layout)
    if len(techs) < 2:
        layout.set_status("qa", "calibration", "skipped")
        return {"needed": False, "reason": f"{len(techs)} valid scorecard(s); calibration needs 2+"}
    _scoring.score_run(cfg, layout, calibrated=False)
    c = layout.calibration_work()
    _reset(c)
    if layout.calibration_out().exists():
        shutil.rmtree(layout.calibration_out())
    for t in techs:
        _copy(layout.scorecard(t), c / "scorecards" / f"{t}.json")
        _copy(layout.qa_report(t), c / "qa_reports" / f"{t}.md")
        for name in ("acceptance.json", "perf.json", "summary.json"):
            _copy(layout.harness_results(t) / name, c / "harness_results" / t / name)
    _copy(layout.scores_preliminary_json, c / "scores.preliminary.json")
    _copy(layout.spec_dir / "SPEC.md", c / "SPEC.md")
    _copy(_config.RUBRIC_DIR / "RUBRIC.md", c / "RUBRIC.md")
    rubric = _scoring.load_rubric(cfg)
    mapping = {"RUN_ID": run_id, "TECHNOLOGIES": ", ".join(techs),
               "CATEGORIES": _scoring.categories_markdown(rubric),
               "MAX_DELTA": f"{float(rubric['objective'].get('calibration_max_delta', 2.0)):g}"}
    brief = c / "BRIEF.md"
    brief.write_text(render(["qa_calibrate.md"], mapping), encoding="utf-8")
    layout.set_status("qa", "calibration", "running")
    return {"needed": True, "technologies": techs, "dir": str(c), "brief": str(brief),
            "agent_prompt": agent_prompt(f"You are the QA calibrator for benchmark run `{run_id}`.", c, brief)}


def finish_calibration(cfg: dict, run_id: str) -> dict:
    layout = _layout(cfg, run_id)
    _copy(layout.calibration_work() / "calibration.json", layout.calibration_json())
    raw = util.read_json(layout.calibration_json())
    if not isinstance(raw, dict):
        layout.set_status("qa", "calibration", "failed")
        return {"ok": False, "problems": ["qa/calibration/calibration.json missing or not an object"]}
    rubric = _scoring.load_rubric(cfg)
    _, warnings = _scorecard.sanitize_calibration(raw, _valid_scorecards(cfg, layout),
                                                  [c["id"] for c in _scoring.qa_categories(rubric)])
    layout.set_status("qa", "calibration", "succeeded")
    return {"ok": True, "warnings": warnings}


def finalize(cfg: dict, run_id: str) -> dict:
    """scores.json (calibrated when calibration.json exists) and the report."""
    from . import report as _report

    layout = _layout(cfg, run_id)
    scores = _scoring.score_run(cfg, layout, calibrated=True)
    path = _report.write_report(cfg, layout)
    prof = scores.get("default_profile")
    overall = {t: (v.get("overall") or {}).get(prof) for t, v in (scores.get("technologies") or {}).items()}
    return {"ranking": scores.get("ranking"), "profile": prof, "overall": overall,
            "calibrated": scores.get("calibrated"), "warnings": scores.get("warnings", []),
            "scores": str(layout.scores_json), "report": str(path)}


def status(cfg: dict, run_id: str) -> dict:
    layout = _layout(cfg, run_id)
    run = layout.load_run()
    techs = [t["id"] for t in run.get("technologies", [])]
    rows = {}
    for t in techs:
        b = util.read_json(layout.build_json(t), {}) or {}
        s = util.read_json(layout.harness_results(t) / "summary.json", {}) or {}
        acc = s.get("acceptance") or {}
        rows[t] = {"build": (run.get("build") or {}).get("status", {}).get(t),
                   "tokens": (b.get("totals") or {}).get("total_tokens"),
                   "delivery_valid": b.get("delivery_valid"),
                   "harness": f"{acc.get('passed', 0)}/{acc.get('total', 0)}" if s else None,
                   "qa": (run.get("qa") or {}).get("status", {}).get(t),
                   "scorecard": layout.scorecard(t).is_file()}
    return {"run_id": run_id, "spec": (run.get("spec") or {}).get("name"),
            "builder_model": (run.get("build") or {}).get("model"),
            "qa": (run.get("qa") or {}).get("status", {}).get("plan"),
            "calibration": (run.get("qa") or {}).get("status", {}).get("calibration"),
            "technologies": rows, "scores": layout.scores_json.is_file(),
            "report": str(layout.report_dir / "report.md") if (layout.report_dir / "report.md").is_file() else None}


def set_qa_model(cfg: dict, run_id: str, model: str) -> None:
    layout = _layout(cfg, run_id)
    layout.update_run(lambda d: d.setdefault("qa", {}).update({"model": model, "started_at": util.now_iso()}))
