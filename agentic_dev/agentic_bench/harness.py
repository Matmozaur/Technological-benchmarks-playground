"""Clean rebuild + shared harness for one technology (docs/ARCHITECTURE.md §7). No model.

In `work/<run>/qa/<tech>/`:
  subject/          fresh copy of the delivered workspace (no build outputs, no .git, no .claude)
  harness/          the spec's harness plus a fresh copy of harness_lib
  harness_results/  build.log, test.log, acceptance.json, perf.json, summary.json
Steps: scripts/build.sh, scripts/test.sh, then (if the build worked) the shared
acceptance and perf suites. Results are copied to `runs/<run>/qa/<tech>/harness_results/`.
"""
from __future__ import annotations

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
        t = lambda k: float(get(cfg, f"harness.{k}_timeout_minutes", 20))  # noqa: E731
        for key, script in (("build", "build.sh"), ("tests", "test.sh")):
            if (subject / "scripts" / script).is_file():
                summary[key] = run_step(["bash", f"scripts/{script}"], subject, t("build" if key == "build" else "test"),
                                        results / f"{key}.log")
            else:
                summary[key] = _not_run(f"scripts/{script} missing")
        if summary["build"].get("exit_code") == 0 and not summary["build"]["timed_out"]:
            summary["acceptance"] = run_step(["bash", str(harness / "run_acceptance.sh"), str(subject), str(results)],
                                             qa, t("acceptance"), results / "acceptance.log")
            perf_env = dict(os.environ, HARNESS_PERF_SCALE=str(get(cfg, "harness.perf_scale", 1.0)))
            summary["perf"] = run_step(["bash", str(harness / "run_perf.sh"), str(subject), str(results)],
                                       qa, t("perf"), results / "perf.log", env=perf_env)
        else:
            summary["acceptance"] = _not_run("clean rebuild failed")
            summary["perf"] = _not_run("clean rebuild failed")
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
