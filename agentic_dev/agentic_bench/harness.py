"""Clean rebuild + shared harness for one technology (docs/ARCHITECTURE.md §7). No model.

In `work/<run>/qa/<tech>/`:
  subject/          fresh copy of the delivered workspace (nothing .gitignore names, no build outputs, .git or .claude)
  harness/          the spec's harness plus a fresh copy of harness_lib
  harness_results/  build.log, test.log, acceptance.json, perf.json, summary.json
Steps: scripts/build.sh, scripts/test.sh, then (if the build worked) the shared
acceptance and perf suites. Results are copied to `runs/<run>/qa/<tech>/harness_results/`.
A spec with an open interface (harness/adapter_template.py) needs the evaluator's adapter.py
first: `run_harness` then stops after the tests, and `run_adapted` runs the suites later.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from . import config as _config
from . import util
from .config import get


def prepare_harness_dir(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    util.copy_tree(src, dst, ignore_any={"__pycache__", ".pytest_cache"})
    lib = dst / "harness_lib"
    if lib.exists():
        shutil.rmtree(lib)
    shutil.copytree(_config.HARNESS_LIB, lib, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def harness_sha256(harness: Path) -> str:
    """Fingerprint of a prepared harness (spec suites + harness_lib), so that results measured
    by different versions are never taken for repeats of each other."""
    h = hashlib.sha256()
    for f in sorted(p for p in harness.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        h.update(f.relative_to(harness).as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def run_step(cmd: list[str], cwd: Path, timeout_min: float, log: Path, env: dict | None = None) -> dict:
    """Run `cmd`, log its output, kill the whole process group on timeout."""
    start = time.monotonic()
    with open(log, "wb") as out:
        out.write(f"$ {' '.join(cmd)}   (cwd {cwd})\n".encode())
        out.flush()
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True, env=env)
        timed_out = False
        try:
            proc.wait(timeout=timeout_min * 60)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
        out.write(f"\n[exit {proc.returncode}{', timed out' if timed_out else ''}]\n".encode())
    return {"ran": True, "exit_code": proc.returncode, "timed_out": timed_out,
            "duration_s": round(time.monotonic() - start, 2)}


def _build_cache(layout, tech: str) -> tuple[str, ...]:
    """The technology profile's `build_cache` globs (none for a generic technology)."""
    from .technologies import technology_from_json
    try:
        run = layout.load_run()
    except FileNotFoundError:
        return ()
    for entry in run.get("technologies") or []:
        if entry.get("id") == tech:
            return technology_from_json(entry).build_cache
    return ()


PENDING = "waiting for the evaluator's adapter.py"


def is_open(harness_dir: Path | None) -> bool:
    """True when the builder designs the interface, so the suites need an adapter per build."""
    return bool(harness_dir) and (Path(harness_dir) / "adapter_template.py").is_file()


def _not_run(reason: str) -> dict:
    return {"ran": False, "exit_code": None, "timed_out": False, "duration_s": 0.0, "reason": reason}


def run_harness(cfg: dict, layout, tech: str, harness_src: Path) -> dict:
    qa = layout.qa_work(tech)
    subject, harness, results = qa / "subject", qa / "harness", qa / "harness_results"
    for d in (subject, harness, results):
        if d.exists():
            shutil.rmtree(d)
    results.mkdir(parents=True)
    workspace = layout.workspace(tech)
    summary: dict = {"technology": tech, "started_at": util.now_iso()}
    if not workspace.is_dir():
        summary.update(build=_not_run("no workspace"), tests=_not_run("no workspace"),
                       acceptance=_not_run("no workspace"), perf=_not_run("no workspace"))
    else:
        util.copy_subject(workspace, subject)
        prepare_harness_dir(harness_src, harness)
        summary["harness_sha256"] = harness_sha256(harness)
        t = lambda k: float(get(cfg, f"harness.{k}_timeout_minutes", 20))  # noqa: E731
        for key, script in (("build", "build.sh"), ("tests", "test.sh")):
            if (subject / "scripts" / script).is_file():
                summary[key] = run_step(["bash", f"scripts/{script}"], subject, t("build" if key == "build" else "test"),
                                        results / f"{key}.log")
            else:
                summary[key] = _not_run(f"scripts/{script} missing")
            if key == "build" and summary["build"].get("exit_code") == 0 and not summary["build"]["timed_out"]:
                # right after the build, before scripts/test.sh adds test builds and caches
                summary["program_size"] = util.program_size(subject, _build_cache(layout, tech))
        if summary["build"].get("exit_code") != 0 or summary["build"]["timed_out"]:
            summary.update(acceptance=_not_run("clean rebuild failed"), perf=_not_run("clean rebuild failed"))
        elif is_open(harness_src):
            summary.update(acceptance=_not_run(PENDING), perf=_not_run(PENDING))
        else:
            _run_suites(cfg, qa, summary)
    return _finish(layout, tech, summary)


def run_adapted(cfg: dict, layout, tech: str, harness_src: Path) -> dict:
    """Second half for an open interface: the shared suites through `qa/<tech>/adapter.py`, on the
    already rebuilt subject. The adapter is stored with the results."""
    qa = layout.qa_work(tech)
    results = qa / "harness_results"
    summary = util.read_json(results / "summary.json")
    prepare_harness_dir(harness_src, qa / "harness")      # pristine, whatever the evaluator did to it
    summary["harness_sha256"] = harness_sha256(qa / "harness")
    for stale in ("acceptance.json", "perf.json", "perf_details.json"):
        (results / stale).unlink(missing_ok=True)
    shutil.copy2(qa / "adapter.py", results / "adapter.py")
    _run_suites(cfg, qa, summary)
    return _finish(layout, tech, summary)


def _run_suites(cfg: dict, qa: Path, summary: dict) -> None:
    subject, harness, results = qa / "subject", qa / "harness", qa / "harness_results"
    env = dict(os.environ, HARNESS_PERF_SCALE=str(get(cfg, "harness.perf_scale", 1.0)))
    env.pop("HARNESS_ADAPTER", None)
    for key in ("acceptance", "perf"):
        summary[key] = run_step(["bash", str(harness / f"run_{key}.sh"), str(subject), str(results)], qa,
                                float(get(cfg, f"harness.{key}_timeout_minutes", 20)), results / f"{key}.log", env=env)


def _finish(layout, tech: str, summary: dict) -> dict:
    """Add the counts, write summary.json and copy the results to runs/."""
    results = layout.qa_work(tech) / "harness_results"
    acc = util.read_json(results / "acceptance.json") or {}
    summary["acceptance"].update({k: int(acc.get(k) or 0) for k in ("total", "passed", "failed", "errored", "skipped")})
    perf = util.read_json(results / "perf.json") or {}
    metrics = [m for m in perf.get("metrics") or [] if isinstance(m, dict)]
    summary["perf"].update(metrics=len(metrics), metrics_missing=sum(1 for m in metrics if m.get("value") is None))
    summary["finished_at"] = util.now_iso()
    util.write_json(results / "summary.json", summary)
    out = layout.harness_results(tech)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(results, out)
    return summary


def summary_text(summary: dict | None) -> str:
    """Short bullet summary for the QA brief."""
    if not isinstance(summary, dict):
        return "- no harness results"

    def st(step: dict | None, label: str) -> str:
        step = step or {}
        if not step.get("ran"):
            return f"- {label}: not run ({step.get('reason', '')})"
        if step.get("timed_out"):
            return f"- {label}: TIMED OUT after {step.get('duration_s', 0):.0f}s"
        res = "ok" if step.get("exit_code") == 0 else f"FAILED (exit {step.get('exit_code')})"
        return f"- {label}: {res} in {step.get('duration_s', 0):.1f}s"

    acc = summary.get("acceptance") or {}
    perf = summary.get("perf") or {}
    lines = [st(summary.get("build"), "clean rebuild (scripts/build.sh)"),
             st(summary.get("tests"), "delivered tests (scripts/test.sh)")]
    lines.append(f"- shared acceptance suite: {acc.get('passed', 0)}/{acc.get('total', 0)} passed, "
                 f"{acc.get('failed', 0)} failed, {acc.get('errored', 0)} errored" if acc.get("ran")
                 else st(acc, "shared acceptance suite"))
    lines.append(f"- shared perf suite: {perf.get('metrics', 0)} metrics, {perf.get('metrics_missing', 0)} not produced"
                 if perf.get("ran") else st(perf, "shared perf suite"))
    return "\n".join(lines)
