"""harness.run_harness() (phase B0, ARCHITECTURE.md §7.2) with a fake sandbox that
runs commands locally, against a tiny synthetic subject and a tiny harness.

Also exports helpers (LocalSandbox, write_subject, write_harness, write_lib) for test_qa.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic_bench import config, harness, util  # noqa: E402
from agentic_bench.config import load_config  # noqa: E402
from agentic_bench.layout import RunLayout  # noqa: E402


@dataclass
class ExecResult:
    returncode: int
    timed_out: bool
    duration_s: float
    stdout: str
    stderr: str


class LocalSandbox:
    """Stand-in for agentic_bench.sandbox.Sandbox: runs everything on the host."""

    def __init__(self, workdir: Path, mode: str = "local", name: str = "test", **kw):
        self.mode, self.workdir, self.name = mode, Path(workdir), name
        self.kw = kw
        self.calls: list[tuple[str, dict]] = []

    def __enter__(self):
        self.workdir.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, *exc):
        return False

    def exec(self, argv, *, env=None, timeout_s=None, as_root=False, cwd=None, on_stdout_line=None):
        start = time.monotonic()
        try:
            p = subprocess.run(argv, cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True,
                               text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            return ExecResult(124, True, time.monotonic() - start, out, "")
        return ExecResult(p.returncode, False, time.monotonic() - start, p.stdout, p.stderr)

    def sh(self, script: str, **kw) -> ExecResult:
        self.calls.append((script, kw))
        return self.exec(["bash", "-c", script], **kw)

    def path(self, host_path: Path) -> str:
        return str(Path(host_path).resolve())

    def plugin_path(self, plugin: str) -> str:
        return str(config.PLUGINS_DIR / plugin)


def _write(path: Path, text: str, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    if executable:
        path.chmod(0o755)


def write_subject(ws: Path, *, build_exit: int = 0, delivery: bool = True, setup: bool = False) -> Path:
    """A tiny 'word count' CLI delivery."""
    ws.mkdir(parents=True, exist_ok=True)
    if delivery:
        util.write_json(ws / "delivery.json", {
            "schema_version": "1.0", "technology": "bash", "kind": "cli",
            "setup": "scripts/setup.sh" if setup else None,
            "build": "scripts/build.sh", "test": "scripts/test.sh", "run": "scripts/run.sh",
            "http": None, "requirements": {"FR-1": "done"}, "known_limitations": [],
            "extensions_used": [],
        })
    _write(ws / "README.md", "# toy\n")
    _write(ws / "DELIVERY.md", "# delivery\n")
    _write(ws / "CLAUDE.md", "builder instructions\n")
    _write(ws / ".claude" / "settings.json", "{}\n")
    _write(ws / "node_modules" / "junk.js", "x\n")
    _write(ws / "scripts" / "setup.sh", 'cd "$(dirname "$0")/.." && touch setup.flag\n')
    _write(ws / "scripts" / "build.sh", f'cd "$(dirname "$0")/.." && echo building && touch built.flag && exit {build_exit}\n')
    _write(ws / "scripts" / "test.sh", 'cd "$(dirname "$0")/.." && echo "1 test passed"\n')
    _write(ws / "scripts" / "run.sh",
           'cd "$(dirname "$0")/.." && python3 -c "import sys; print(len(sys.stdin.read().split()))"\n')
    _write(ws / "src" / "main.sh", "echo hi\n")
    return ws


ACCEPTANCE = r'''
#!/usr/bin/env bash
# usage: run_acceptance.sh <subject_dir> <out_dir>
python3 - "$1" "$2" <<'EOF'
import json, os, subprocess, sys
subject, out = sys.argv[1], sys.argv[2]
r = subprocess.run(["bash", os.path.join(subject, "scripts", "run.sh")], input="a b c",
                   capture_output=True, text=True)
tests = [
    {"id": "cli.count", "requirements": ["FR-1"], "tags": ["functional"],
     "status": "passed" if r.stdout.strip() == "3" else "failed", "duration_s": 0.01, "message": r.stderr},
    {"id": "cli.built", "requirements": ["FR-1"], "tags": ["functional"],
     "status": "passed" if os.path.exists(os.path.join(subject, "built.flag")) else "failed",
     "duration_s": 0.0, "message": ""},
    {"id": "cli.skip", "requirements": [], "tags": ["edge_case"], "status": "skipped",
     "duration_s": 0.0, "message": ""},
]
c = lambda s: sum(1 for t in tests if t["status"] == s)
json.dump({"schema_version": "1.0", "total": len(tests), "passed": c("passed"), "failed": c("failed"),
           "errored": c("errored"), "skipped": c("skipped"), "duration_s": 0.1, "tests": tests},
          open(os.path.join(out, "acceptance.json"), "w"))
EOF
'''

PERF = r'''
#!/usr/bin/env bash
python3 - "$1" "$2" <<'EOF'
import json, os, sys
json.dump({"schema_version": "1.0", "metrics": [
    {"name": "wall_s", "value": 0.05, "unit": "s", "better": "lower", "kind": "performance", "description": ""},
    {"name": "peak_rss_mb", "value": None, "unit": "MB", "better": "lower", "kind": "resource",
     "description": "", "error": "not measured"}], "notes": ""},
    open(os.path.join(sys.argv[2], "perf.json"), "w"))
EOF
'''


def write_harness(hdir: Path, *, acceptance: str = ACCEPTANCE, perf: str | None = PERF) -> Path:
    _write(hdir / "run_acceptance.sh", acceptance, executable=True)
    if perf is not None:
        _write(hdir / "run_perf.sh", perf, executable=True)
    _write(hdir / "HARNESS.md", "# harness\n\n- cli.count -> FR-1\n")
    _write(hdir / "tests" / "test_cli.py", "# tests\n")
    _write(hdir / "harness_lib" / "__init__.py", "VERSION = 'stale'\n")
    return hdir


def write_lib(libdir: Path) -> Path:
    _write(libdir / "__init__.py", "VERSION = 'current'\n")
    _write(libdir / "measure.py", "# measure\n")
    return libdir


def make_layout(tmp: Path, techs: dict[str, Path]) -> tuple[dict, RunLayout]:
    cfg = load_config(overrides=[f'paths.runs_dir="{tmp / "runs"}"',
                                 f'paths.local_workdir_root="{tmp / "work"}"',
                                 "harness.build_timeout_minutes=1", "harness.test_timeout_minutes=1",
                                 "harness.acceptance_timeout_minutes=1", "harness.perf_timeout_minutes=1"])
    layout = RunLayout(cfg, "hrun")
    layout.root.mkdir(parents=True, exist_ok=True)
    util.write_json(layout.run_json, {"run_id": "hrun", "technologies": [{"id": t} for t in techs]})
    for tech, ws in techs.items():
        util.write_json(layout.build_json(tech), {"technology": tech, "status": "succeeded",
                                                  "workspace": str(ws) if ws else None})
    return cfg, layout


class HarnessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-harness-"))
        self.lib = write_lib(self.tmp / "lib")
        self.patch = mock.patch.object(config, "HARNESS_LIB", self.lib)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, tech="toy", **subject_kw):
        ws = write_subject(self.tmp / "ws" / tech, **subject_kw)
        cfg, layout = make_layout(self.tmp, {tech: ws})
        write_harness(layout.qa_plan_out() / "harness")
        work = self.tmp / "qa" / tech
        sb = LocalSandbox(work)
        with sb:
            summary = harness.run_harness(cfg, layout, tech, sb, work)
        return summary, work, sb, layout

    def test_successful_run(self) -> None:
        summary, work, sb, _ = self._run()
        self.assertEqual(util.read_json(work / "harness_results" / "summary.json"), summary)
        self.assertEqual(summary["build"]["exit_code"], 0)
        self.assertTrue(summary["build"]["ran"])
        self.assertEqual(summary["builder_tests"]["exit_code"], 0)
        self.assertFalse(summary["setup"]["ran"])                # not declared
        acc = summary["acceptance"]
        self.assertTrue(acc["ran"])
        self.assertEqual((acc["total"], acc["passed"], acc["failed"], acc["skipped"]), (3, 2, 0, 1))
        self.assertEqual(summary["perf"]["metrics"], 2)
        self.assertEqual(summary["perf"]["metrics_failed"], 1)
        for log in ("build.log", "test.log", "acceptance.log", "perf.log"):
            self.assertTrue((work / "harness_results" / log).is_file(), log)
        self.assertIn("building", (work / "harness_results" / "build.log").read_text())
        # subject/probe copies: CLAUDE.md renamed, .claude and node_modules dropped
        for d in ("subject", "probe"):
            self.assertTrue((work / d / "CLAUDE.builder.md").is_file())
            self.assertFalse((work / d / "CLAUDE.md").exists())
            self.assertFalse((work / d / ".claude").exists())
            self.assertFalse((work / d / "node_modules").exists())
        self.assertTrue((work / "subject" / "built.flag").exists())       # build ran in subject
        self.assertFalse((work / "probe" / "built.flag").exists())        # never in probe
        log = util.git(work / "probe", "log", "--oneline").stdout
        self.assertIn("baseline", log)
        self.assertEqual(util.git_diff_stats(work / "probe")["files_changed"], 0)
        # harness copied, harness_lib refreshed with the current library
        self.assertTrue((work / "harness" / "run_acceptance.sh").is_file())
        self.assertIn("current", (work / "harness" / "harness_lib" / "__init__.py").read_text())
        self.assertTrue((work / "harness" / "harness_lib" / "measure.py").is_file())
        # every command went through sandbox.sh with sandbox paths and a timeout
        self.assertTrue(all(kw.get("timeout_s") == 60 for _, kw in sb.calls))
        self.assertTrue(any("run_acceptance.sh" in s and str((work / "subject").resolve()) in s
                            for s, _ in sb.calls))
        self.assertIn("shared acceptance suite: 2/3 passed", harness.summary_text(summary))

    def test_setup_runs_as_root_when_declared(self) -> None:
        summary, work, sb, _ = self._run(setup=True)
        self.assertEqual(summary["setup"]["exit_code"], 0)
        setup_calls = [kw for s, kw in sb.calls if "setup.sh" in s]
        self.assertEqual(len(setup_calls), 1)
        self.assertTrue(setup_calls[0]["as_root"])
        self.assertTrue((work / "subject" / "setup.flag").exists())
        self.assertTrue(all(not kw.get("as_root") for s, kw in sb.calls if "setup.sh" not in s))

    def test_failed_build_skips_acceptance_and_perf(self) -> None:
        summary, work, sb, _ = self._run(build_exit=3)
        self.assertEqual(summary["build"]["exit_code"], 3)
        self.assertFalse(summary["acceptance"]["ran"])
        self.assertEqual(summary["acceptance"]["reason"], "build failed")
        self.assertFalse(any("run_acceptance.sh" in s or "run_perf.sh" in s for s, _ in sb.calls))
        acc = util.read_json(work / "harness_results" / "acceptance.json")
        self.assertEqual((acc["total"], acc["error"]), (0, "build failed"))
        perf = util.read_json(work / "harness_results" / "perf.json")
        self.assertEqual((perf["metrics"], perf["error"]), ([], "build failed"))
        self.assertIn("FAILED (exit 3)", harness.summary_text(summary))

    def test_missing_delivery_json_falls_back_to_scripts(self) -> None:
        summary, work, _, _ = self._run(delivery=False)
        self.assertEqual(summary["build"]["exit_code"], 0)
        self.assertTrue(summary["setup"]["ran"])      # no delivery.json: present scripts are tried
        self.assertTrue(any("delivery.json missing" in n for n in summary["notes"]))
        self.assertEqual(summary["scripts"]["build"], "scripts/build.sh")
        self.assertEqual(summary["scripts"]["setup"], "scripts/setup.sh")

    def test_missing_scripts_recorded_as_not_run(self) -> None:
        ws = write_subject(self.tmp / "ws" / "bare", delivery=False)
        shutil.rmtree(ws / "scripts")
        cfg, layout = make_layout(self.tmp, {"bare": ws})
        write_harness(layout.qa_plan_out() / "harness")
        work = self.tmp / "qa" / "bare"
        summary = harness.run_harness(cfg, layout, "bare", LocalSandbox(work), work)
        self.assertFalse(summary["build"]["ran"])
        self.assertFalse(summary["builder_tests"]["ran"])
        self.assertTrue(summary["acceptance"]["ran"])     # build not *failed*: acceptance still tried
        self.assertEqual(summary["acceptance"]["passed"], 0)

    def test_harness_without_output_gets_stub(self) -> None:
        ws = write_subject(self.tmp / "ws" / "toy")
        cfg, layout = make_layout(self.tmp, {"toy": ws})
        write_harness(layout.qa_plan_out() / "harness", acceptance="#!/usr/bin/env bash\nexit 7\n", perf=None)
        work = self.tmp / "qa" / "toy"
        summary = harness.run_harness(cfg, layout, "toy", LocalSandbox(work), work)
        self.assertEqual(summary["acceptance"]["exit_code"], 7)
        acc = util.read_json(work / "harness_results" / "acceptance.json")
        self.assertEqual(acc["total"], 0)
        self.assertIn("did not write a valid acceptance.json", acc["error"])
        perf = util.read_json(work / "harness_results" / "perf.json")
        self.assertIn("harness has no run_perf.sh", perf["error"])

    def test_no_workspace(self) -> None:
        cfg, layout = make_layout(self.tmp, {"ghost": self.tmp / "does-not-exist"})
        work = self.tmp / "qa" / "ghost"
        summary = harness.run_harness(cfg, layout, "ghost", LocalSandbox(work), work)
        self.assertIn("delivered workspace not found", summary["error"])
        self.assertEqual(util.read_json(work / "harness_results" / "acceptance.json")["total"], 0)

    def test_rerun_replaces_previous_results(self) -> None:
        _, work, _, layout = self._run()
        (work / "subject" / "stale.txt").write_text("x")
        (work / "harness_results" / "old.log").write_text("x")
        harness.run_harness(layout.cfg, layout, "toy", LocalSandbox(work), work)
        self.assertFalse((work / "subject" / "stale.txt").exists())
        self.assertFalse((work / "harness_results" / "old.log").exists())

    def test_prepare_harness_dir(self) -> None:
        src = write_harness(self.tmp / "src_harness")
        dst = self.tmp / "dst_harness"
        (dst / "leftover").mkdir(parents=True)
        harness.prepare_harness_dir(src, dst)
        self.assertFalse((dst / "leftover").exists())
        self.assertTrue((dst / "tests" / "test_cli.py").is_file())
        self.assertIn("current", (dst / "harness_lib" / "__init__.py").read_text())
        # the source is untouched
        self.assertIn("stale", (src / "harness_lib" / "__init__.py").read_text())
        # in place: only the library is refreshed
        harness.prepare_harness_dir(src, src)
        self.assertIn("current", (src / "harness_lib" / "__init__.py").read_text())
        self.assertTrue((src / "run_acceptance.sh").is_file())


if __name__ == "__main__":
    unittest.main()
