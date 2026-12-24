"""Phase B0 — deterministic harness run per technology, no LLM (ARCHITECTURE.md §7.2).

Runs inside the technology's QA sandbox (profile setup already applied):
copy the delivered workspace to subject/ and probe/, copy the shared harness,
run setup/build/test from the delivery contract, then the shared acceptance and
perf suites, and write harness_results/summary.json.
"""
from __future__ import annotations

import shlex
import shutil
from pathlib import Path
from typing import Any

from . import config as _config
from . import util
from .config import get
from .layout import RunLayout

SCHEMA_VERSION = "1.0"
DEFAULT_SCRIPTS = {
    "setup": "scripts/setup.sh",
    "build": "scripts/build.sh",
    "test": "scripts/test.sh",
}


def prepare_harness_dir(src: Path, dst: Path) -> None:
    """Copy harness dir `src` to `dst` and (re)install the current harness_lib.

    `dst/harness_lib` is always replaced by `config.HARNESS_LIB`, so a harness
    never runs against a stale or agent-edited copy of the library. `src` may be
    the same directory as `dst` (only the library is refreshed then).
    """
    src, dst = Path(src), Path(dst)
    if src.resolve() != dst.resolve():
        if dst.exists():
            shutil.rmtree(dst)
        dst.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            util.copy_tree(src, dst, ignore_any={"__pycache__", ".pytest_cache"})
    else:
        dst.mkdir(parents=True, exist_ok=True)
    lib_src = Path(_config.HARNESS_LIB)
    lib_dst = dst / "harness_lib"
    if lib_src.is_dir():
        if lib_dst.exists() or lib_dst.is_symlink():
            if lib_dst.is_dir() and not lib_dst.is_symlink():
                shutil.rmtree(lib_dst)
            else:
                lib_dst.unlink()
        shutil.copytree(lib_src, lib_dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    else:
        util.log(f"warning: harness library not found at {lib_src}; {lib_dst} not refreshed")


def _not_run(reason: str = "") -> dict:
    d: dict[str, Any] = {"ran": False, "exit_code": None, "duration_s": 0.0, "timed_out": False}
    if reason:
        d["reason"] = reason
    return d


def _safe_rel(subject: Path, rel: Any) -> str | None:
    """A script path declared in delivery.json, if it is relative, stays inside
    the subject and exists."""
    if not isinstance(rel, str) or not rel.strip():
        return None
    p = Path(rel.strip())
    if p.is_absolute() or ".." in p.parts:
        return None
    full = subject / p
    try:
        full.resolve().relative_to(subject.resolve())
    except ValueError:
        return None
    return p.as_posix() if full.is_file() else None


def _resolve_scripts(subject: Path, delivery: dict | None) -> tuple[dict[str, str | None], list[str]]:
    """Script (relative path) per step, from delivery.json with fallbacks."""
    notes: list[str] = []
    scripts: dict[str, str | None] = {}
    for step, default in DEFAULT_SCRIPTS.items():
        if isinstance(delivery, dict):
            declared = delivery.get(step)
            if step == "setup" and not declared:
                scripts[step] = None          # setup is optional and runs only when declared
                continue
            rel = _safe_rel(subject, declared)
            if rel is None and declared:
                notes.append(f"delivery.json {step}={declared!r} is not a runnable script inside "
                             f"the workspace")
            if rel is None:
                rel = _safe_rel(subject, default)
                if rel:
                    notes.append(f"{step}: falling back to {default}")
            scripts[step] = rel
        else:
            scripts[step] = _safe_rel(subject, default)
    return scripts, notes


def _log_exec(log_path: Path, title: str, res: Any) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8", errors="replace") as f:
        f.write(f"$ {title}\n")
        f.write(f"# exit_code={res.returncode} timed_out={res.timed_out} "
                f"duration_s={res.duration_s:.2f}\n")
        f.write("\n----- stdout -----\n")
        f.write(res.stdout or "")
        f.write("\n----- stderr -----\n")
        f.write(res.stderr or "")
        f.write("\n")


def _step(sandbox: Any, cwd: Path, command: str, timeout_s: float, log_path: Path,
          *, as_root: bool = False) -> dict:
    script = f"cd {shlex.quote(sandbox.path(cwd))} && {command}"
    try:
        res = sandbox.sh(script, timeout_s=timeout_s, as_root=as_root)
    except Exception as exc:  # sandbox failure must not abort the whole harness run
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(f"$ {command}\n# sandbox error: {exc!r}\n", encoding="utf-8")
        return {"ran": True, "exit_code": None, "duration_s": 0.0, "timed_out": False,
                "error": f"sandbox error: {exc}"}
    _log_exec(log_path, command, res)
    return {"ran": True, "exit_code": res.returncode, "duration_s": round(res.duration_s, 3),
            "timed_out": bool(res.timed_out)}


def _failed(step: dict) -> bool:
    return bool(step.get("ran")) and (step.get("exit_code") != 0 or step.get("timed_out"))


def _empty_acceptance(error: str) -> dict:
    return {"schema_version": SCHEMA_VERSION, "total": 0, "passed": 0, "failed": 0, "errored": 0,
            "skipped": 0, "duration_s": 0.0, "tests": [], "error": error}


def _empty_perf(error: str) -> dict:
    return {"schema_version": SCHEMA_VERSION, "metrics": [], "notes": f"skipped: {error}",
            "error": error}


def _acceptance_counts(acc: dict) -> dict:
    tests = acc.get("tests") if isinstance(acc.get("tests"), list) else []
    counts = {}
    for key in ("total", "passed", "failed", "errored", "skipped"):
        v = acc.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            counts[key] = int(v)
        elif key == "total":
            counts[key] = len(tests)
        else:
            counts[key] = sum(1 for t in tests if isinstance(t, dict) and t.get("status") == key)
    return counts


def run_harness(cfg: dict, layout: RunLayout, tech: str, sandbox: Any, qa_work: Path) -> dict:
    """Phase B0 for one technology; writes qa_work/harness_results/summary.json."""
    qa_work = Path(qa_work)
    results = qa_work / "harness_results"
    subject, probe, harness_dst = qa_work / "subject", qa_work / "probe", qa_work / "harness"
    for d in (results, subject, probe):
        if d.exists():
            shutil.rmtree(d)
    results.mkdir(parents=True, exist_ok=True)
    timeout = {k: float(get(cfg, f"harness.{k}_timeout_minutes", 20)) * 60
               for k in ("setup", "build", "test", "acceptance", "perf")}
    summary: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION, "technology": tech, "started_at": util.now_iso(),
        "setup": _not_run(), "build": _not_run(), "builder_tests": _not_run(),
        "acceptance": {**_not_run(), "total": 0, "passed": 0, "failed": 0, "errored": 0, "skipped": 0},
        "perf": {**_not_run(), "metrics": 0},
        "notes": [],
    }

    def finish() -> dict:
        summary["finished_at"] = util.now_iso()
        util.write_json(results / "summary.json", summary)
        return summary

    # 1. subject/ and probe/
    workspace = layout.delivered_workspace(tech)
    summary["subject_source"] = str(workspace) if workspace else None
    if workspace is None or not workspace.is_dir():
        err = f"delivered workspace not found ({workspace})"
        summary["error"] = err
        util.write_json(results / "acceptance.json", _empty_acceptance(err))
        util.write_json(results / "perf.json", _empty_perf(err))
        return finish()
    util.copy_subject(workspace, subject)
    util.copy_subject(workspace, probe)
    util.git_init_baseline(probe, "baseline: delivered workspace")

    # 2. harness/
    harness_src = layout.qa_plan_out() / "harness"
    harness_ok = (harness_src / "run_acceptance.sh").is_file()
    if harness_ok:
        prepare_harness_dir(harness_src, harness_dst)
    else:
        summary["notes"].append(f"shared harness missing: {harness_src / 'run_acceptance.sh'}")
    summary["harness_available"] = harness_ok

    # 3. setup / build / builder tests
    delivery = util.read_json(subject / "delivery.json")
    if not isinstance(delivery, dict):
        delivery = None
        summary["notes"].append("delivery.json missing or invalid; using scripts/*.sh defaults")
    scripts, notes = _resolve_scripts(subject, delivery)
    summary["notes"] += notes
    summary["scripts"] = scripts

    if scripts["setup"]:
        summary["setup"] = _step(sandbox, subject, f"bash {shlex.quote(scripts['setup'])}",
                                 timeout["setup"], results / "setup.log", as_root=True)
    for step, key in (("build", "build"), ("test", "builder_tests")):
        if scripts[step]:
            summary[key] = _step(sandbox, subject, f"bash {shlex.quote(scripts[step])}",
                                 timeout[step], results / f"{step}.log")
        else:
            summary[key] = _not_run(f"no {DEFAULT_SCRIPTS[step]} in the delivery")
    if summary["build"].get("reason"):
        summary["notes"].append(summary["build"]["reason"])

    # 4. acceptance / perf
    q = lambda p: shlex.quote(sandbox.path(p))  # noqa: E731
    build_failed = _failed(summary["build"])
    for name, script, out_file, empty in (
        ("acceptance", "run_acceptance.sh", "acceptance.json", _empty_acceptance),
        ("perf", "run_perf.sh", "perf.json", _empty_perf),
    ):
        out_path = results / out_file
        if build_failed:
            util.write_json(out_path, empty("build failed"))
            summary[name]["reason"] = "build failed"
            continue
        if not (harness_dst / script).is_file():
            util.write_json(out_path, empty(f"harness has no {script}"))
            summary[name]["reason"] = f"harness has no {script}"
            continue
        cmd = f"bash {q(harness_dst / script)} {q(subject)} {q(results)}"
        step = _step(sandbox, qa_work, cmd, timeout[name], results / f"{name}.log")
        summary[name].update(step)
        data = util.read_json(out_path)
        if not isinstance(data, dict):
            why = "timed out" if step.get("timed_out") else f"exit code {step.get('exit_code')}"
            err = f"{script} did not write a valid {out_file} ({why})"
            util.write_json(out_path, empty(err))
            summary[name]["error"] = err
            data = {}
        if name == "acceptance":
            summary[name].update(_acceptance_counts(data) if data else
                                 {"total": 0, "passed": 0, "failed": 0, "errored": 0, "skipped": 0})
        else:
            metrics = data.get("metrics") if isinstance(data.get("metrics"), list) else []
            summary[name]["metrics"] = len(metrics)
            summary[name]["metrics_failed"] = sum(
                1 for m in metrics if isinstance(m, dict) and m.get("value") is None)
    return finish()


def summary_text(summary: dict | None) -> str:
    """Short human-readable harness summary (for the {{HARNESS_SUMMARY}} placeholder)."""
    if not isinstance(summary, dict):
        return "No harness results are available."

    def st(step: dict | None, label: str) -> str:
        step = step or {}
        if not step.get("ran"):
            why = step.get("reason")
            return f"{label}: not run" + (f" ({why})" if why else "")
        if step.get("timed_out"):
            return f"{label}: TIMED OUT after {step.get('duration_s', 0):.0f}s"
        res = "ok" if step.get("exit_code") == 0 else f"FAILED (exit {step.get('exit_code')})"
        return f"{label}: {res} in {step.get('duration_s', 0):.1f}s"

    lines = []
    if summary.get("error"):
        lines.append(f"- harness error: {summary['error']}")
    if summary.get("setup", {}).get("ran"):
        lines.append("- " + st(summary.get("setup"), "setup (scripts/setup.sh)"))
    lines.append("- " + st(summary.get("build"), "clean build (scripts/build.sh)"))
    lines.append("- " + st(summary.get("builder_tests"), "builder tests (scripts/test.sh)"))
    acc = summary.get("acceptance") or {}
    if acc.get("ran"):
        lines.append(f"- shared acceptance suite: {acc.get('passed', 0)}/{acc.get('total', 0)} passed, "
                     f"{acc.get('failed', 0)} failed, {acc.get('errored', 0)} errored, "
                     f"{acc.get('skipped', 0)} skipped")
    else:
        lines.append("- " + st(acc, "shared acceptance suite"))
    perf = summary.get("perf") or {}
    if perf.get("ran"):
        lines.append(f"- perf suite: {perf.get('metrics', 0)} metrics "
                     f"({perf.get('metrics_failed', 0)} not produced)")
    else:
        lines.append("- " + st(perf, "perf suite"))
    for n in summary.get("notes") or []:
        lines.append(f"- note: {n}")
    return "\n".join(lines)
