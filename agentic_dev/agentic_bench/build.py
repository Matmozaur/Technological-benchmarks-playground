"""Build phase (docs/ARCHITECTURE.md §5): one isolated, fully automatic Claude Code
session per technology implements the spec from scratch.

    create_run()  -> freeze spec, resolve technologies, write run.json
    run_builds()  -> build every (pending) technology in parallel
    build_one()   -> seed workspace, sandbox, phase prepare + build, validate, build.json
"""
from __future__ import annotations

import copy
import importlib.util
import json
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, util
from .claude_runner import run_claude, sum_phases
from .config import get
from .layout import RunLayout, new_run_id
from .sandbox import open_sandbox, remove_tree, sandbox_notes
from .spec import freeze_spec, load_spec, parse_kind
from .technologies import Technology, resolve_technology, tech_id, technology_from_json

SCHEMA_VERSION = "1.0"
BUILDER_PLUGIN = "builder-toolkit"
# Module-level so tests can point them at temp dirs.
PROMPTS_DIR: Path = config.PROMPTS_DIR
DELIVERY_RULES: Path = config.BUILDER_TOOLKIT / "hooks" / "delivery_rules.py"

TERMINAL_OK = {"succeeded"}
TERMINAL_FAILED = {"failed", "timeout", "budget_exceeded"}

# Fallbacks used only when a prompt template is missing (logged as a warning).
_FALLBACK_TEMPLATES = {
    "CLAUDE.md.tmpl": (
        "# Builder instructions\n\n"
        "You are an autonomous software engineer working completely alone, without any human\n"
        "in the loop. Implement the software specified in SPEC.md in {{TECH_LABEL}}\n"
        "(technology id `{{TECH_ID}}`, run `{{RUN_ID}}`).\n\n"
        "## Technology\n\n{{TECH_HINTS}}\n\n## Environment\n\n{{SANDBOX_NOTES}}\n\n"
        "## Delivery contract\n\n"
        "Leave delivery.json, README.md, DELIVERY.md, scripts/build.sh, scripts/test.sh and\n"
        "scripts/run.sh in the workspace root (see the builder-toolkit delivery-contract skill).\n"
    ),
    "prepare.md": (
        "Read SPEC.md and CLAUDE.md. Write PLAN.md (architecture, requirement -> component\n"
        "mapping, test strategy) for a {{TECH_LABEL}} implementation. You may extend your own\n"
        "tooling (project skills, subagents, MCP servers, plugins, system packages); log every\n"
        "extension in EXTENSIONS.md (write 'none' if you add nothing). Do not write production\n"
        "code yet.\n"
    ),
    "build.md": (
        "Implement everything in SPEC.md in {{TECH_LABEL}}, following PLAN.md if present. Test it\n"
        "thoroughly and produce the complete delivery contract described in CLAUDE.md. Work\n"
        "fully autonomously; nobody will answer questions.\n"
    ),
}

# Never committed: heavy, generated or vendored directories (mirrors util.copy_subject).
_GIT_EXCLUDE = (
    "# agentic-bench: keep generated/vendored dirs out of the delivery commits\n"
    + "".join(f"{d}/\n" for d in sorted(util.IGNORE_ANY_DEPTH - {".git"}))
    + "".join(f"/{d}/\n" for d in sorted(util.IGNORE_TOP_LEVEL))
    + "*.pyc\n"
)


# ================================================================== create
def create_run(cfg: dict, spec_arg: str, tech_args: list[str], run_id: str | None = None) -> RunLayout:
    """Freeze the spec into a new run dir, resolve technologies, write run.json."""
    spec = load_spec(spec_arg)
    techs: list[Technology] = []
    seen: set[str] = set()
    for arg in tech_args or []:
        t = resolve_technology(arg)
        if t.id in seen:
            continue
        seen.add(t.id)
        techs.append(t)
    if not techs:
        raise ValueError("no technologies given (use --tech python go ...)")
    mode = str(get(cfg, "sandbox.mode", "docker"))
    if mode not in ("docker", "local"):
        raise ValueError(f"unknown sandbox.mode {mode!r}")

    run_id = run_id or new_run_id(spec.name)
    if util.slugify(run_id) != run_id:
        raise ValueError(f"invalid run id {run_id!r} (allowed: lowercase a-z 0-9 . _ -)")
    layout = RunLayout(cfg, run_id)
    if layout.root.exists():
        raise FileExistsError(f"run directory already exists: {layout.root} "
                              f"(choose another --run-id or use `build {run_id}` to rebuild)")
    layout.root.mkdir(parents=True)
    freeze_spec(spec, layout.spec_dir)
    data = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "created_at": util.now_iso(),
        "spec": spec.to_json(),
        "technologies": [t.to_json() for t in techs],
        "build": {
            "model": get(cfg, "build.model"),
            "sandbox": mode,
            "work_root": str(layout.work_root(mode)),
            "config": _config_snapshot(cfg),
            "status": {t.id: "pending" for t in techs},
        },
    }
    layout.save_run(data)
    return layout


def _config_snapshot(cfg: dict) -> dict:
    return {
        "build": copy.deepcopy(cfg.get("build", {})),
        "sandbox": copy.deepcopy(cfg.get("sandbox", {})),       # pass_env holds names, never values
        "claude": {"bin": get(cfg, "claude.bin"), "extra_args": get(cfg, "claude.extra_args", [])},
    }


# ==================================================================== run
def _run_technologies(cfg: dict, layout: RunLayout, techs: list[str] | None) -> list[Technology]:
    data = layout.load_run()
    known = {e["id"]: e for e in data.get("technologies", [])}
    if not techs:
        return [technology_from_json(e) for e in data.get("technologies", [])]
    out: list[Technology] = []
    for arg in techs:
        tid = arg if arg in known else tech_id(arg)
        if tid in known:
            t = technology_from_json(known[tid])
        else:
            t = resolve_technology(arg)
            util.log(f"adding technology {t.id!r} to run {layout.run_id}", prefix="build")

            def _add(d: dict, t: Technology = t) -> None:
                d.setdefault("technologies", []).append(t.to_json())
                d.setdefault("build", {}).setdefault("status", {})[t.id] = "pending"
            layout.update_run(_add)
            known[t.id] = t.to_json()
        if all(t.id != o.id for o in out):
            out.append(t)
    return out


def run_builds(cfg: dict, layout: RunLayout, techs: list[str] | None = None, force: bool = False) -> dict[str, str]:
    """Build the run's technologies (or `techs`) in parallel; returns {tech: status}."""
    selected = _run_technologies(cfg, layout, techs)
    mode = str(get(cfg, "sandbox.mode", "docker"))

    def _meta(d: dict) -> None:
        b = d.setdefault("build", {})
        b["model"] = get(cfg, "build.model")
        b["sandbox"] = mode
        b["work_root"] = str(layout.work_root(mode))
        b["config"] = _config_snapshot(cfg)
    layout.update_run(_meta)

    statuses: dict[str, str] = {}
    todo: list[Technology] = []
    for t in selected:
        prev = (util.read_json(layout.build_json(t.id), {}) or {}).get("status")
        if prev in TERMINAL_OK | TERMINAL_FAILED and not force:
            statuses[t.id] = prev
            note = "" if prev in TERMINAL_OK else " — use --force to retry"
            util.log(f"skipping: already built ({prev}){note}", prefix=t.id)
            continue
        statuses[t.id] = "pending"
        todo.append(t)

    def _one(t: Technology) -> str:
        layout.set_status("build", t.id, "running")
        try:
            status = build_one(cfg, layout, t).get("status", "failed")
        except Exception as e:  # build_one already guards itself; this is the last line of defence
            status = "failed"
            util.log(f"build crashed: {e!r}", prefix=t.id)
            _write_failed(cfg, layout, t, f"{type(e).__name__}: {e}")
        layout.set_status("build", t.id, status)
        util.log(f"build finished: {status}", prefix=t.id)
        return status

    if todo:
        workers = max(1, min(int(get(cfg, "build.max_parallel", 1) or 1), len(todo)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="build") as pool:
            for t, status in zip(todo, pool.map(_one, todo)):
                statuses[t.id] = status
    return {t.id: statuses[t.id] for t in selected}


def _write_failed(cfg: dict, layout: RunLayout, tech: Technology, error: str) -> dict:
    mode = str(get(cfg, "sandbox.mode", "docker"))
    data = _build_json_skeleton(cfg, layout, tech, mode, util.now_iso())
    data.update({"status": "failed", "error": error, "finished_at": util.now_iso(),
                 "delivery_valid": False, "delivery_problems": [f"build crashed: {error}"]})
    util.write_json(layout.build_json(tech.id), data)
    return data


def _build_json_skeleton(cfg: dict, layout: RunLayout, tech: Technology, mode: str, started: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "technology": tech.id,
        "label": tech.label,
        "status": "running",
        "delivery_valid": False,
        "delivery_problems": [],
        "delivery_warnings": [],
        "workspace": str(layout.build_workspace(tech.id, mode)),
        "model": get(cfg, "build.model"),
        "sandbox": mode,
        "started_at": started,
        "finished_at": None,
        "phases": [],
        "totals": sum_phases([]),
        "artifacts": {"files": 0, "loc_total": 0, "loc_by_ext": {}, "test_files": 0},
        "extensions": {"skills_added": [], "agents_added": [], "mcp_servers": [], "plugins_enabled": []},
        "error": None,
    }


# ================================================================ prompts
def builder_prompt_mapping(cfg: dict, layout: RunLayout, tech: Technology) -> dict[str, str]:
    mode = str(get(cfg, "sandbox.mode", "docker"))
    return {
        "TECH_ID": tech.id,
        "TECH_LABEL": tech.label,
        "TECH_HINTS": tech.hints.strip(),
        "RUN_ID": layout.run_id,
        "SANDBOX_NOTES": sandbox_notes(mode),
    }


def render_builder_template(name: str, mapping: dict[str, str], log_prefix: str = "build") -> str:
    path = Path(PROMPTS_DIR) / "builder" / name
    if path.is_file():
        text = util.render_file(path, mapping)
    else:
        util.log(f"warning: prompt template {path} missing; using the built-in fallback", prefix=log_prefix)
        text = util.render(_FALLBACK_TEMPLATES[name], mapping)
    left = util.unresolved_placeholders(text)
    if left:
        util.log(f"warning: {name} has unresolved placeholders: {', '.join(left)}", prefix=log_prefix)
    return text


# ============================================================ validation
_rules_module = None


def _delivery_rules():
    """The builder-toolkit Stop hook's rule module, so the orchestrator and the
    hook judge deliveries identically. None if it is missing or broken."""
    global _rules_module
    if _rules_module is not None:
        return _rules_module or None
    try:
        spec = importlib.util.spec_from_file_location("_abench_delivery_rules", DELIVERY_RULES)
        if spec is None or spec.loader is None:
            raise ImportError(str(DELIVERY_RULES))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not callable(getattr(mod, "check_workspace", None)):
            raise ImportError("check_workspace missing")
        _rules_module = mod
    except Exception as e:
        util.log(f"warning: delivery rules {DELIVERY_RULES} unavailable ({e!r}); using built-in checks",
                 prefix="build")
        _rules_module = False
    return _rules_module or None


def _check_delivery(workspace: Path) -> tuple[list[str], list[str]]:
    mod = _delivery_rules()
    if mod is not None:
        try:
            res = mod.check_workspace(Path(workspace))
            soft = list(getattr(res, "soft_problems", []) or [])
            hard = [p for p in res.problems if p not in soft]
            return hard, soft + list(res.warnings)
        except Exception as e:
            util.log(f"warning: delivery rules crashed ({e!r}); using built-in checks", prefix="build")
    return validate_delivery_builtin(workspace), []


def validate_delivery(workspace: Path) -> list[str]:
    """Delivery-contract problems (§5.1); empty list = valid."""
    return _check_delivery(Path(workspace))[0]


def validate_delivery_builtin(workspace: Path) -> list[str]:
    """The core §5.1 rules, used when the builder-toolkit rules cannot be loaded."""
    ws = Path(workspace)
    if not ws.is_dir():
        return [f"workspace {ws} does not exist"]
    problems: list[str] = []
    dj = ws / "delivery.json"
    delivery = None
    if not dj.is_file():
        problems.append("delivery.json is missing")
    else:
        try:
            delivery = json.loads(dj.read_text(encoding="utf-8"))
        except (ValueError, OSError) as e:
            problems.append(f"delivery.json is not valid JSON: {e}")
        if delivery is not None and not isinstance(delivery, dict):
            problems.append("delivery.json must contain a JSON object")
            delivery = None
    if delivery is not None:
        for key in ("kind", "build", "test", "run"):
            if not delivery.get(key):
                problems.append(f"delivery.json: required key '{key}' is missing")
        kind = delivery.get("kind")
        if kind and kind not in ("cli", "http"):
            problems.append(f"delivery.json: 'kind' must be \"cli\" or \"http\" (got {kind!r})")
        else:
            spec_md = ws / "SPEC.md"
            spec_kind = parse_kind(spec_md.read_text(encoding="utf-8", errors="replace")) if spec_md.is_file() else None
            if kind and spec_kind and kind != spec_kind:
                problems.append(f"delivery.json: kind {kind!r} does not match the SPEC.md ## Interface kind {spec_kind!r}")
        for key in ("setup", "build", "test", "run"):
            value = delivery.get(key)
            if not value:
                continue
            if not isinstance(value, str) or Path(value).is_absolute():
                problems.append(f"delivery.json: '{key}' must be a relative path, got {value!r}")
                continue
            target = ws / value
            try:
                target.resolve().relative_to(ws.resolve())
            except ValueError:
                problems.append(f"delivery.json: '{key}' points outside the workspace: {value!r}")
                continue
            if not target.is_file():
                problems.append(f"delivery.json: '{key}' references {value!r}, which does not exist")
    for doc in ("README.md", "DELIVERY.md"):
        if not (ws / doc).is_file():
            problems.append(f"{doc} is missing")
    return problems


def detect_extensions(workspace: Path) -> dict:
    """Tooling the builder added to itself (§4.3 `extensions`)."""
    ws = Path(workspace)
    claude_dir = ws / ".claude"
    skills_dir, agents_dir = claude_dir / "skills", claude_dir / "agents"
    skills = sorted(p.name for p in skills_dir.iterdir() if p.is_dir()) if skills_dir.is_dir() else []
    agents = sorted({p.stem for p in agents_dir.rglob("*.md")}) if agents_dir.is_dir() else []
    mcp = util.read_json(ws / ".mcp.json", {}) or {}
    servers = mcp.get("mcpServers") if isinstance(mcp, dict) else None
    mcp_servers = sorted(servers) if isinstance(servers, dict) else []
    plugins: set[str] = set()
    for name in ("settings.json", "settings.local.json"):
        s = util.read_json(claude_dir / name, {}) or {}
        enabled = s.get("enabledPlugins") if isinstance(s, dict) else None
        if isinstance(enabled, dict):
            plugins.update(k for k, v in enabled.items() if v)
        elif isinstance(enabled, list):
            plugins.update(str(k) for k in enabled)
    return {"skills_added": skills, "agents_added": agents, "mcp_servers": mcp_servers,
            "plugins_enabled": sorted(plugins)}


# ================================================================== build
def _seed_workspace(layout: RunLayout, ws: Path, mapping: dict[str, str], prefix: str) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "CLAUDE.md").write_text(render_builder_template("CLAUDE.md.tmpl", mapping, prefix), encoding="utf-8")
    spec_md = layout.spec_dir / "SPEC.md"
    (ws / "SPEC.md").write_text(spec_md.read_text(encoding="utf-8"), encoding="utf-8")
    assets = layout.spec_dir / "assets"
    if assets.is_dir():
        util.copy_tree(assets, ws / "spec_assets")
    util.write_json(ws / ".claude" / "settings.json", {"enableAllProjectMcpServers": True})
    # Information barrier (CLAUDE.md rule 3): nothing QA-only may reach a builder.
    for forbidden in ("qa_notes.md", "harness"):
        if (ws / forbidden).exists():
            raise RuntimeError(f"information barrier violated: {forbidden} in builder workspace")
    util.git(ws, "init", "-q", "-b", "main")
    exclude = ws / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text(_GIT_EXCLUDE, encoding="utf-8")
    util.git_init_baseline(ws, "seed")


def _phase_limits(cfg: dict, phase: str) -> dict:
    return {
        "max_turns": int(get(cfg, f"build.{phase}.max_turns", 100)),
        "max_budget_usd": float(get(cfg, f"build.{phase}.max_budget_usd", 10.0)),
        "timeout_s": float(get(cfg, f"build.{phase}.timeout_minutes", 60)) * 60.0,
    }


def _build_status(build_phase: dict | None, problems: list[str], error: str | None) -> str:
    if build_phase is not None:
        if build_phase.get("subtype") == "timeout":
            return "timeout"
        if build_phase.get("subtype") == "error_max_budget_usd":
            return "budget_exceeded"
    if error or build_phase is None:
        return "failed"
    if build_phase.get("is_error") or build_phase.get("subtype") == "no_result" or problems:
        return "failed"
    return "succeeded"


def build_one(cfg: dict, layout: RunLayout, tech: Technology) -> dict:
    """Build one technology end to end; always writes and returns build.json."""
    mode = str(get(cfg, "sandbox.mode", "docker"))
    prefix = tech.id
    bdir = layout.build_dir(tech.id)
    bdir.mkdir(parents=True, exist_ok=True)
    started = util.now_iso()
    data = _build_json_skeleton(cfg, layout, tech, mode, started)
    ws = layout.build_workspace(tech.id, mode)
    model = str(get(cfg, "build.model"))
    effort = str(get(cfg, "build.effort", "") or "")
    phases: list[dict] = []
    build_phase: dict | None = None
    error: str | None = None
    util.log(f"building with {model} in {mode} mode -> {ws}", prefix=prefix)
    try:
        # Fresh start: a rebuild never inherits the previous attempt's files.
        for old in (layout.build_transcript(tech.id, "prepare"), layout.build_transcript(tech.id, "build"),
                    layout.build_sandbox_log(tech.id)):
            old.unlink(missing_ok=True)
        remove_tree(cfg, ws)
        util.write_json(layout.build_json(tech.id), data)

        mapping = builder_prompt_mapping(cfg, layout, tech)
        _seed_workspace(layout, ws, mapping, prefix)
        name = f"abench-{layout.run_id}-build-{tech.id}"
        with open_sandbox(cfg, name=name, workdir=ws, log_path=layout.build_sandbox_log(tech.id),
                          tech_setup=tech.setup) as sb:
            common = dict(role="builder", model=model, plugin=BUILDER_PLUGIN, tech=tech.id, effort=effort)
            resume: str | None = None
            if get(cfg, "build.self_tooling_phase", True):
                util.log("phase prepare", prefix=prefix)
                sid = str(uuid.uuid4())
                prep = run_claude(cfg, sb, prompt=render_builder_template("prepare.md", mapping, prefix),
                                  phase="prepare", session_id=sid,
                                  transcript_path=layout.build_transcript(tech.id, "prepare"),
                                  enforce_delivery=False, **common, **_phase_limits(cfg, "prepare"))
                phases.append(prep)
                util.log(f"prepare: {prep['subtype']} ${prep['total_cost_usd']:.2f} "
                         f"{prep['num_turns']} turns", prefix=prefix)
                if prep.get("session_initialized") and prep.get("session_id"):
                    resume = prep["session_id"]
                else:
                    util.log("prepare produced no session; build starts a fresh one", prefix=prefix)
            build_prompt = render_builder_template("build.md", mapping, prefix)
            enforce = bool(get(cfg, "build.enforce_delivery_hook", True))
            limits = _phase_limits(cfg, "build")
            transcript = layout.build_transcript(tech.id, "build")
            util.log("phase build" + (f" (resuming {resume})" if resume else ""), prefix=prefix)
            build_phase = run_claude(cfg, sb, prompt=build_prompt, phase="build",
                                     resume=resume, session_id=None if resume else str(uuid.uuid4()),
                                     transcript_path=transcript, enforce_delivery=enforce,
                                     **common, **limits)
            if resume and not build_phase.get("session_initialized") and not build_phase.get("timed_out"):
                util.log("resuming the prepare session failed; retrying build with a fresh session",
                         prefix=prefix)
                build_phase["name"] = "build_resume_failed"
                phases.append(build_phase)
                build_phase = run_claude(cfg, sb, prompt=build_prompt, phase="build",
                                         session_id=str(uuid.uuid4()), transcript_path=transcript,
                                         enforce_delivery=enforce, **common, **limits)
            phases.append(build_phase)
            util.log(f"build: {build_phase['subtype']} ${build_phase['total_cost_usd']:.2f} "
                     f"{build_phase['num_turns']} turns {build_phase['wall_clock_s']:.0f}s", prefix=prefix)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        util.log(f"build error: {error}", prefix=prefix)
        try:
            log = layout.build_sandbox_log(tech.id)
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"[{util.now_iso()}] build_one error:\n{traceback.format_exc()}\n")
        except OSError:
            pass

    if ws.is_dir():
        problems, warnings = _check_delivery(ws)
        try:
            data["artifacts"] = util.count_loc(ws)
            data["extensions"] = detect_extensions(ws)
            util.git_commit_all(ws, "delivery")
        except Exception as e:  # metrics are best effort; never lose build.json over them
            util.log(f"warning: post-build analysis failed: {e!r}", prefix=prefix)
    else:
        problems, warnings = [f"workspace {ws} was not created"], []
    data.update({
        "status": _build_status(build_phase, problems, error),
        "delivery_valid": not problems,
        "delivery_problems": problems,
        "delivery_warnings": warnings,
        "finished_at": util.now_iso(),
        "phases": phases,
        "totals": sum_phases(phases),
        "error": error,
    })
    util.write_json(layout.build_json(tech.id), data)
    return data
