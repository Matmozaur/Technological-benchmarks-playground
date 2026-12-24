"""QA phase orchestration (docs/ARCHITECTURE.md §7): A plan, B0 harness, B evaluate,
C calibrate, then scoring and the report.

`run_qa()` is started separately from the build (normally with another model).
Finished steps are skipped unless `force`:
  plan done        = qa/plan/harness/run_acceptance.sh exists
  tech done        = qa/<tech>/scorecard.json is valid   (phase harness: summary.json exists)
  calibration done = qa/calibration/calibration.json exists
"""
from __future__ import annotations

import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import config as _config
from . import harness as _harness
from . import scorecard as _scorecard
from . import scoring as _scoring
from . import util
from .config import get
from .layout import RunLayout

PHASES = ("all", "plan", "harness", "evaluate", "calibrate")
OK_STATUSES = ("succeeded", "skipped")

# Placeholders supplied to each prompts/qa template (a template may use any subset).
_EVALUATE_KEYS = ("TECH_ID", "TECH_LABEL", "RUN_ID", "SANDBOX_NOTES", "CATEGORIES",
                  "REQUIREMENT_IDS", "HARNESS_SUMMARY")
_CALIBRATE_KEYS = ("RUN_ID", "TECHNOLOGIES", "CATEGORIES", "MAX_DELTA", "SANDBOX_NOTES")
TEMPLATE_PLACEHOLDERS: dict[str, tuple[str, ...]] = {
    "plan_CLAUDE.md.tmpl": ("RUN_ID", "SANDBOX_NOTES", "HAS_QA_NOTES", "SPEC_NAME", "REQUIREMENT_IDS"),
    "plan.md": ("RUN_ID", "SANDBOX_NOTES", "HAS_QA_NOTES", "SPEC_NAME", "REQUIREMENT_IDS"),
    "evaluate_CLAUDE.md.tmpl": _EVALUATE_KEYS,
    "evaluate.md": _EVALUATE_KEYS,
    "repair.md": _EVALUATE_KEYS + ("ERRORS",),
    "calibrate.md": _CALIBRATE_KEYS,
    "calibrate_CLAUDE.md.tmpl": _CALIBRATE_KEYS,   # optional
}


class QAError(RuntimeError):
    """A QA step cannot run (missing template, missing harness, ...)."""


# ------------------------------------------------- late-bound collaborators
# Resolved at call time so this module imports even before those modules exist,
# and so tests can monkeypatch `qa.open_sandbox`, `qa.run_claude`, ...
def open_sandbox(cfg: dict, **kw: Any):
    from .sandbox import open_sandbox as _open
    return _open(cfg, **kw)


def sandbox_notes(mode: str) -> str:
    try:
        from .sandbox import sandbox_notes as _notes
    except ImportError:
        return ""
    return _notes(mode)


def run_claude(cfg: dict, sandbox: Any, **kw: Any) -> dict:
    from .claude_runner import run_claude as _run
    return _run(cfg, sandbox, **kw)


def resolve_technology(arg: str):
    from .technologies import resolve_technology as _resolve
    return _resolve(arg)


def write_report(cfg: dict, layout: RunLayout) -> Path:
    from .report import write_report as _write
    return _write(cfg, layout)


# ------------------------------------------------------------------- helpers
def _template(name: str) -> Path:
    path = Path(_config.PROMPTS_DIR) / "qa" / name
    if not path.is_file():
        raise QAError(f"prompt template missing: {path}")
    return path


def _render(name: str, mapping: dict[str, Any], *, what: str) -> str:
    text = util.render_file(_template(name), mapping)
    left = util.unresolved_placeholders(text)
    if left:
        util.log(f"warning: {name} has unresolved placeholders {left}", what)
    return text


def _copy_file(src: Path, dst: Path) -> bool:
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def _copy_dir(src: Path, dst: Path) -> bool:
    if not src.is_dir():
        return False
    if dst.exists():
        shutil.rmtree(dst)
    util.copy_tree(src, dst)
    return True


def _same(a: Path, b: Path) -> bool:
    return Path(a).resolve() == Path(b).resolve()


def _reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _limits(cfg: dict, phase: str) -> dict:
    return {
        "max_turns": int(get(cfg, f"qa.{phase}.max_turns", 100)),
        "max_budget_usd": float(get(cfg, f"qa.{phase}.max_budget_usd", 5.0)),
        "timeout_s": float(get(cfg, f"qa.{phase}.timeout_minutes", 30)) * 60,
    }


def _failure_status(metrics: dict | None) -> str:
    m = metrics or {}
    if m.get("timed_out") or m.get("subtype") == "timeout":
        return "timeout"
    if "budget" in str(m.get("subtype", "")):
        return "budget_exceeded"
    return "failed"


def _requirements(run: dict, layout: RunLayout) -> list[str]:
    reqs = (run.get("spec") or {}).get("requirements")
    if isinstance(reqs, list) and reqs:
        return [r["id"] for r in reqs if isinstance(r, dict) and r.get("id")]
    from .spec import load_spec
    return load_spec(layout.spec_dir).requirement_ids()


def _tech_info(tech: str, run: dict):
    """The Technology recorded in run.json (keeps generic labels such as "Zig 0.13")."""
    entry = next((t for t in run.get("technologies", [])
                  if isinstance(t, dict) and t.get("id") == tech), None)
    try:
        if entry is not None and not entry.get("has_profile", False):
            from .technologies import technology_from_json
            return technology_from_json(entry)       # generic: keep the original label
        return resolve_technology(tech)              # profiled: read the profile file
    except Exception:  # unknown/unavailable profile module: neutral defaults
        label = (entry or {}).get("label")
        return SimpleNamespace(id=tech, label=label or tech, setup="", hints="", check="",
                               has_profile=False)


def extract_change_request(qa_notes: str) -> str | None:
    """The `## Change request ...` section of qa_notes.md, if any."""
    lines = qa_notes.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+.*change request", line, re.IGNORECASE)
        if not m:
            continue
        level = len(m.group(1))
        body = []
        for nxt in lines[i + 1:]:
            h = re.match(r"^(#{1,6})\s", nxt)
            if h and len(h.group(1)) <= level:
                break
            body.append(nxt)
        text = "\n".join(body).strip()
        if text:
            return text
    return None


class _Ctx:
    """Shared state of one `run_qa` invocation."""

    def __init__(self, cfg: dict, layout: RunLayout, force: bool):
        self.cfg, self.layout, self.force = cfg, layout, force
        self.mode = get(cfg, "sandbox.mode", "docker")
        self.model = get(cfg, "qa.model", "sonnet")
        self.effort = get(cfg, "qa.effort", "") or ""
        self.run = layout.load_run()
        self.rubric = _scoring.load_rubric(cfg)
        self.qa_ids = [c["id"] for c in _scoring.qa_categories(self.rubric)]
        self.all_ids = [c["id"] for c in self.rubric["categories"]]
        self.req_ids = _requirements(self.run, layout)
        self.errors: list[str] = []
        self.outcomes: dict[str, str] = {}

    def validate_card(self, path: Path, tech: str) -> tuple[Any, list[str]]:
        card = util.read_json(path)
        if card is None:
            return None, [f"{path.name} is missing or is not valid JSON"]
        return card, _scorecard.validate(card, self.req_ids, self.qa_ids,
                                         all_category_ids=self.all_ids, technology=tech)

    def status(self, key: str, status: str) -> None:
        self.outcomes[key] = status
        self.layout.set_status("qa", key, status)

    def fail(self, key: str, msg: str, status: str = "failed") -> str:
        util.log(f"error: {msg}", key)
        self.errors.append(f"{key}: {msg}")
        self.status(key, status)
        return status


# ------------------------------------------------------------------- phase A
def _plan_ready(layout: RunLayout) -> bool:
    return (layout.qa_plan_out() / "harness" / "run_acceptance.sh").is_file()


def _use_spec_harness(ctx: _Ctx) -> str:
    """Spec ships harness/: copy it instead of generating one."""
    layout, out = ctx.layout, ctx.layout.qa_plan_out()
    spec = layout.spec_dir
    out.mkdir(parents=True, exist_ok=True)
    _harness.prepare_harness_dir(spec / "harness", out / "harness")
    if not _copy_file(spec / "TEST_PLAN.md", out / "TEST_PLAN.md") and not (out / "TEST_PLAN.md").exists():
        hm = spec / "harness" / "HARNESS.md"
        body = hm.read_text(encoding="utf-8") if hm.is_file() else "See harness/ for the tests."
        (out / "TEST_PLAN.md").write_text(
            "# Test plan\n\nThe shared harness was provided with the spec "
            "(QA phase A was skipped).\n\n" + body + "\n", encoding="utf-8")
    if not _copy_file(spec / "CHANGE_REQUEST.md", out / "CHANGE_REQUEST.md") \
            and not (out / "CHANGE_REQUEST.md").exists():
        notes = spec / "qa_notes.md"
        cr = extract_change_request(notes.read_text(encoding="utf-8")) if notes.is_file() else None
        (out / "CHANGE_REQUEST.md").write_text(
            "# Change request (extensibility probe)\n\n" + (cr or (
                "No change request was provided with the spec. Choose one small, realistic "
                "feature consistent with SPEC.md, describe it in QA_REPORT.md and attempt it "
                "in probe/.")) + "\n", encoding="utf-8")
    if not _plan_ready(layout):
        return ctx.fail("plan", f"spec harness has no run_acceptance.sh ({spec / 'harness'})")
    util.log("spec ships a harness: QA plan skipped (harness provided)", "plan")
    ctx.status("plan", "skipped")
    return "skipped"


def _run_plan(ctx: _Ctx, regenerate_harness: bool) -> str:
    layout = ctx.layout
    if _plan_ready(layout) and not (ctx.force or regenerate_harness):
        util.log("plan already done; skipping (use --force to redo)", "plan")
        ctx.outcomes["plan"] = "skipped"
        return "skipped"
    if (layout.spec_dir / "harness").is_dir() and not regenerate_harness:
        return _use_spec_harness(ctx)
    out, work = layout.qa_plan_out(), layout.qa_plan_work(ctx.mode)
    try:
        mapping = {
            "RUN_ID": layout.run_id,
            "SANDBOX_NOTES": sandbox_notes(ctx.mode),
            "HAS_QA_NOTES": "yes" if (layout.spec_dir / "qa_notes.md").is_file() else "no",
            "SPEC_NAME": (ctx.run.get("spec") or {}).get("name", ""),
            "REQUIREMENT_IDS": ", ".join(ctx.req_ids),
        }
        claude_md = _render("plan_CLAUDE.md.tmpl", mapping, what="plan")
        prompt = _render("plan.md", mapping, what="plan")
    except QAError as exc:
        return ctx.fail("plan", str(exc))
    ctx.status("plan", "running")
    _reset_dir(work)
    if not _same(work, out):
        for stale in ("harness", "TEST_PLAN.md", "CHANGE_REQUEST.md", "transcript.jsonl", "session.json"):
            p = out / stale
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
    out.mkdir(parents=True, exist_ok=True)
    (work / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    _copy_file(layout.spec_dir / "SPEC.md", work / "SPEC.md")
    _copy_file(layout.spec_dir / "qa_notes.md", work / "qa_notes.md")
    _copy_dir(layout.spec_dir / "assets", work / "spec_assets")
    _harness.prepare_harness_dir(work / "harness", work / "harness")
    lim = _limits(ctx.cfg, "plan")
    metrics: dict | None = None
    try:
        with open_sandbox(ctx.cfg, name=f"abench-{layout.run_id}-qa-plan", workdir=work,
                          log_path=out / "sandbox.log") as sb:
            metrics = run_claude(
                ctx.cfg, sb, prompt=prompt, role="qa", phase="plan", model=ctx.model,
                plugin="qa-toolkit", transcript_path=out / "transcript.jsonl", tech=None,
                session_id=str(uuid.uuid4()), effort=ctx.effort, **lim)
    except Exception as exc:
        return ctx.fail("plan", f"QA plan session failed: {exc}")
    finally:
        util.write_json(out / "session.json", [metrics] if metrics else [])
    _harness.prepare_harness_dir(work / "harness", work / "harness")
    if not _same(work, out):
        _copy_file(work / "TEST_PLAN.md", out / "TEST_PLAN.md")
        _copy_file(work / "CHANGE_REQUEST.md", out / "CHANGE_REQUEST.md")
        if (work / "harness").is_dir():
            _harness.prepare_harness_dir(work / "harness", out / "harness")
    if not _plan_ready(layout):
        return ctx.fail("plan", "the QA plan session did not produce harness/run_acceptance.sh",
                        _failure_status(metrics))
    ctx.status("plan", "succeeded")
    return "succeeded"


# ------------------------------------------------------------- phase B0 + B
def _tech_done(ctx: _Ctx, tech: str, harness_only: bool) -> bool:
    if harness_only:
        return (ctx.layout.harness_results(tech) / "summary.json").is_file()
    _, errors = ctx.validate_card(ctx.layout.scorecard(tech), tech)
    return not errors


def _seed_evaluate(ctx: _Ctx, tech: str, work: Path, claude_md: str) -> None:
    layout = ctx.layout
    (work / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    _copy_file(layout.spec_dir / "SPEC.md", work / "SPEC.md")
    _copy_file(layout.spec_dir / "qa_notes.md", work / "qa_notes.md")
    _copy_dir(layout.spec_dir / "assets", work / "spec_assets")
    for name in ("TEST_PLAN.md", "CHANGE_REQUEST.md"):
        _copy_file(layout.qa_plan_out() / name, work / name)
    _copy_file(layout.build_json(tech), work / "build_metrics.json")
    rubric_dir = Path(_config.RUBRIC_DIR)
    for name in ("RUBRIC.md", "scorecard.schema.json"):
        if not _copy_file(rubric_dir / name, work / "rubric" / name):
            util.log(f"warning: {rubric_dir / name} not found; not seeded", tech)
    (work / "evidence").mkdir(parents=True, exist_ok=True)


def _copy_tech_outputs(work: Path, out: Path, names: list[str]) -> None:
    if _same(work, out):
        return
    for name in names:
        src = work / name
        if src.is_dir():
            _copy_dir(src, out / name)
        else:
            _copy_file(src, out / name)


def _run_tech(ctx: _Ctx, tech: str, harness_only: bool) -> str:
    layout, mode = ctx.layout, ctx.mode
    if _tech_done(ctx, tech, harness_only) and not ctx.force:
        util.log("already done; skipping (use --force to redo)", tech)
        ctx.outcomes[tech] = "skipped"
        return "skipped"
    if layout.delivered_workspace(tech) is None:
        return ctx.fail(tech, "build.json has no delivered workspace")
    work, out = layout.qa_tech_work(tech, mode), layout.qa_tech_out(tech)
    info = _tech_info(tech, ctx.run)
    mapping: dict[str, Any] = {
        "TECH_ID": tech,
        "TECH_LABEL": getattr(info, "label", tech) or tech,
        "RUN_ID": layout.run_id,
        "SANDBOX_NOTES": sandbox_notes(mode),
        "CATEGORIES": _scoring.categories_markdown(ctx.rubric),
        "REQUIREMENT_IDS": ", ".join(ctx.req_ids),
    }
    if not harness_only:
        try:  # fail fast, before any expensive work, when a template is missing
            for name in ("evaluate_CLAUDE.md.tmpl", "evaluate.md", "repair.md"):
                _template(name)
        except QAError as exc:
            return ctx.fail(tech, str(exc))
        for d in {work, out}:
            _reset_dir(d)
    else:
        work.mkdir(parents=True, exist_ok=True)
        out.mkdir(parents=True, exist_ok=True)
    ctx.status(tech, "running")
    sessions: list[dict] = []
    last: dict | None = None
    errors: list[str] = ["evaluation did not run"]
    try:
        with open_sandbox(ctx.cfg, name=f"abench-{layout.run_id}-qa-{tech}", workdir=work,
                          log_path=out / "sandbox.log",
                          tech_setup=getattr(info, "setup", "") or "") as sb:
            util.log("B0: running build + shared harness", tech)
            summary = _harness.run_harness(ctx.cfg, layout, tech, sb, work)
            _copy_tech_outputs(work, out, ["harness_results"])
            acc = summary.get("acceptance") or {}
            util.log(f"B0: build={'ok' if _scoring.clean_build_ok(summary) else 'FAILED'} "
                     f"acceptance={acc.get('passed', 0)}/{acc.get('total', 0)}", tech)
            if harness_only:
                ctx.status(tech, "succeeded")
                return "succeeded"

            mapping["HARNESS_SUMMARY"] = _harness.summary_text(summary)
            claude_md = _render("evaluate_CLAUDE.md.tmpl", mapping, what=tech)
            prompt = _render("evaluate.md", mapping, what=tech)
            _seed_evaluate(ctx, tech, work, claude_md)
            lim = _limits(ctx.cfg, "evaluate")
            session_id = str(uuid.uuid4())
            util.log(f"B: QA evaluation session ({ctx.model})", tech)
            last = run_claude(
                ctx.cfg, sb, prompt=prompt, role="qa", phase="evaluate", model=ctx.model,
                plugin="qa-toolkit", transcript_path=out / "transcript.jsonl", tech=tech,
                session_id=session_id, effort=ctx.effort, **lim)
            sessions.append(last)
            _, errors = ctx.validate_card(work / "scorecard.json", tech)
            resume_id = (last or {}).get("session_id") or session_id
            attempts = int(get(ctx.cfg, "qa.repair_attempts", 2))
            for n in range(1, attempts + 1):
                if not errors:
                    break
                util.log(f"scorecard invalid ({len(errors)} errors); repair attempt {n}", tech)
                prompt = _render("repair.md", {**mapping, "ERRORS": "\n".join(f"- {e}" for e in errors)},
                                 what=tech)
                # A repair resumes the evaluate session, so the agent (and the
                # qa-toolkit hooks) still see AGENTIC_BENCH_PHASE=evaluate.
                last = run_claude(
                    ctx.cfg, sb, prompt=prompt, role="qa", phase="evaluate", model=ctx.model,
                    plugin="qa-toolkit", transcript_path=out / "transcript.jsonl",   # appended
                    tech=tech, resume=resume_id, effort=ctx.effort, **lim)
                if isinstance(last, dict):
                    last = {**last, "name": f"repair-{n}"}
                sessions.append(last)
                resume_id = (last or {}).get("session_id") or resume_id
                _, errors = ctx.validate_card(work / "scorecard.json", tech)
    except QAError as exc:
        return ctx.fail(tech, str(exc))
    except Exception as exc:
        util.write_json(out / "session.json", sessions)
        _copy_tech_outputs(work, out, ["scorecard.json", "QA_REPORT.md", "evidence", "harness_results"])
        return ctx.fail(tech, f"QA evaluation failed: {exc!r}")
    if (work / "probe").is_dir():
        try:
            util.write_json(out / "probe_diff.json", util.git_diff_stats(work / "probe"))
        except Exception as exc:  # noqa: BLE001 - diff stats are informational
            util.log(f"warning: probe diff failed: {exc}", tech)
    util.write_json(out / "session.json", sessions)
    _copy_tech_outputs(work, out, ["scorecard.json", "QA_REPORT.md", "evidence", "harness_results"])
    if errors:
        # An invalid scorecard is kept: scoring uses its valid parts (with a warning).
        return ctx.fail(tech, f"no valid scorecard.json ({len(errors)} errors, first: {errors[0]})",
                        _failure_status(last))
    ctx.status(tech, "succeeded")
    util.log("QA evaluation succeeded", tech)
    return "succeeded"


# ------------------------------------------------------------------- phase C
def _valid_scorecards(ctx: _Ctx) -> list[str]:
    techs = []
    for tech in ctx.layout.built_technologies():
        _, errors = ctx.validate_card(ctx.layout.scorecard(tech), tech)
        if not errors:
            techs.append(tech)
    return techs


def _run_calibration(ctx: _Ctx) -> str:
    layout, cfg = ctx.layout, ctx.cfg
    if not get(cfg, "qa.run_calibration", True):
        util.log("calibration disabled (qa.run_calibration = false)", "calibration")
        ctx.status("calibration", "skipped")
        return "skipped"
    techs = _valid_scorecards(ctx)
    if len(techs) < 2:
        util.log(f"calibration skipped: {len(techs)} valid scorecard(s), need >= 2", "calibration")
        ctx.status("calibration", "skipped")
        return "skipped"
    out, work = layout.calibration_out(), layout.calibration_work(ctx.mode)
    cal = layout.calibration_json()
    if cal.is_file() and not ctx.force:
        newer = [t for t in techs if layout.scorecard(t).stat().st_mtime > cal.stat().st_mtime]
        if not newer:
            util.log("calibration already done; skipping (use --force to redo)", "calibration")
            ctx.outcomes["calibration"] = "skipped"
            return "skipped"
        util.log(f"scorecards changed since calibration ({', '.join(newer)}); recalibrating",
                 "calibration")
    max_delta = ctx.rubric["objective"].get("calibration_max_delta", 2.0)
    mapping = {
        "RUN_ID": layout.run_id,
        "TECHNOLOGIES": ", ".join(techs),
        "CATEGORIES": _scoring.categories_markdown(ctx.rubric),
        "MAX_DELTA": f"{float(max_delta):g}",
        "SANDBOX_NOTES": sandbox_notes(ctx.mode),
    }
    try:
        prompt = _render("calibrate.md", mapping, what="calibration")
        claude_md = None
        if (Path(_config.PROMPTS_DIR) / "qa" / "calibrate_CLAUDE.md.tmpl").is_file():
            claude_md = _render("calibrate_CLAUDE.md.tmpl", mapping, what="calibration")
    except QAError as exc:
        return ctx.fail("calibration", str(exc))
    ctx.status("calibration", "running")
    _scoring.score_run(cfg, layout, calibrated=False)
    for d in {work, out}:
        _reset_dir(d)
    if claude_md is not None:
        (work / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    for tech in techs:
        _copy_file(layout.scorecard(tech), work / "scorecards" / f"{tech}.json")
        _copy_file(layout.qa_report(tech), work / "qa_reports" / f"{tech}.md")
        for name in ("acceptance.json", "perf.json", "summary.json"):
            _copy_file(layout.harness_results(tech) / name, work / "harness_results" / tech / name)
    _copy_file(layout.scores_preliminary_json, work / "scores.preliminary.json")
    _copy_file(layout.spec_dir / "SPEC.md", work / "SPEC.md")
    _copy_file(Path(_config.RUBRIC_DIR) / "RUBRIC.md", work / "RUBRIC.md")
    metrics: dict | None = None
    try:
        with open_sandbox(cfg, name=f"abench-{layout.run_id}-qa-calibration", workdir=work,
                          log_path=out / "sandbox.log") as sb:
            metrics = run_claude(
                cfg, sb, prompt=prompt, role="qa", phase="calibrate", model=ctx.model,
                plugin="qa-toolkit", transcript_path=out / "transcript.jsonl", tech=None,
                session_id=str(uuid.uuid4()), effort=ctx.effort, **_limits(cfg, "calibrate"))
    except Exception as exc:
        return ctx.fail("calibration", f"calibration session failed: {exc!r}")
    finally:
        util.write_json(out / "session.json", [metrics] if metrics else [])
    raw = util.read_json(work / "calibration.json")
    if not isinstance(raw, dict):
        return ctx.fail("calibration", "calibration.json missing or not a JSON object",
                        _failure_status(metrics))
    _, warnings = _scorecard.sanitize_calibration(raw, techs, ctx.qa_ids)
    for w in warnings:
        util.log(f"warning: {w}", "calibration")
    if not _same(work, out):
        _copy_file(work / "calibration.json", out / "calibration.json")
    ctx.status("calibration", "succeeded")
    return "succeeded"


# ---------------------------------------------------------------------- main
def run_qa(cfg: dict, layout: RunLayout, *, techs: list[str] | None = None, phase: str = "all",
           regenerate_harness: bool = False, force: bool = False) -> dict:
    """Run the requested QA phase(s). Returns {"ok", "status", "report", "errors"}."""
    if phase not in PHASES:
        raise ValueError(f"unknown QA phase {phase!r} (expected one of {', '.join(PHASES)})")
    ctx = _Ctx(cfg, layout, force)
    mode = ctx.mode

    def _record(d: dict) -> None:
        qa = d.setdefault("qa", {})
        qa.update({
            "model": ctx.model, "effort": ctx.effort, "sandbox": mode,
            "work_root": str(layout.work_root(mode)),
            "started_at": qa.get("started_at") or util.now_iso(),
            "config": {"qa": cfg.get("qa", {}), "harness": cfg.get("harness", {})},
        })
        qa.setdefault("status", {})
    layout.update_run(_record)
    build_model = (ctx.run.get("build") or {}).get("model")
    if build_model and build_model == ctx.model:
        util.log(f"note: QA model equals the builder model ({ctx.model}); a different QA model "
                 "reduces self-preference bias", "qa")

    built = layout.built_technologies()
    selected = list(dict.fromkeys(techs or built))
    for t in [t for t in selected if t not in built]:
        ctx.errors.append(f"{t}: no build.json in this run; not evaluated")
        ctx.outcomes[t] = "failed"
        util.log("no build.json; skipping", t)
    selected = [t for t in selected if t in built]

    report_path: str | None = None
    # A — plan
    if phase in ("all", "plan"):
        _run_plan(ctx, regenerate_harness)
    elif phase in ("harness", "evaluate") and not _plan_ready(layout) \
            and (layout.spec_dir / "harness").is_dir() and not regenerate_harness:
        _use_spec_harness(ctx)

    # B0 + B — per technology
    if phase in ("all", "harness", "evaluate") and selected:
        if not _plan_ready(layout):
            for t in selected:
                ctx.fail(t, "no shared harness (qa/plan/harness/run_acceptance.sh); "
                            "run `qa --phase plan` first")
        else:
            harness_only = phase == "harness"
            workers = max(1, int(get(cfg, "qa.max_parallel", 3)))
            with ThreadPoolExecutor(max_workers=min(workers, len(selected))) as pool:
                futures = {t: pool.submit(_run_tech, ctx, t, harness_only) for t in selected}
                for t, fut in futures.items():
                    try:
                        fut.result()
                    except Exception as exc:  # defensive: _run_tech handles its own errors
                        ctx.fail(t, f"unexpected error: {exc!r}")

    # C — calibrate, then score + report
    if phase in ("all", "calibrate"):
        _run_calibration(ctx)
        try:
            scores = _scoring.score_run(cfg, layout, calibrated=True)
            for w in scores.get("warnings", []):
                util.log(f"warning: {w}", "score")
            report_path = str(write_report(cfg, layout))
            util.log(f"report written: {report_path}", "report")
        except Exception as exc:
            ctx.errors.append(f"score/report: {exc!r}")
            ctx.outcomes["report"] = "failed"
            util.log(f"error: scoring/report failed: {exc!r}", "report")

    status = dict(((layout.load_run().get("qa") or {}).get("status") or {}))
    for key, value in ctx.outcomes.items():
        status.setdefault(key, value)
    ok = bool(ctx.outcomes) and all(s in OK_STATUSES for s in ctx.outcomes.values())
    return {"ok": ok, "status": status, "report": report_path, "errors": ctx.errors,
            "outcomes": dict(ctx.outcomes)}
