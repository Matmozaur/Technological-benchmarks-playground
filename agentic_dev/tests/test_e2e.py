"""End-to-end: run -> build -> qa (harness, evaluate, calibrate) -> score -> report,
in local sandbox mode against tests/fake_claude.py. Zero cost, no network.

Scenarios (see fake_claude.py): python=good, go=buggy, rust=nodelivery.
"""
from __future__ import annotations

import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from agentic_bench import build, cli, qa, util
from agentic_bench.config import load_config
from agentic_bench.layout import RunLayout

TESTS = Path(__file__).resolve().parent
FAKE = TESTS / "fake_claude.py"


def _cfg(tmp: Path, *extra: str) -> dict:
    return load_config(overrides=[
        f'paths.runs_dir="{tmp / "runs"}"',
        f'paths.local_workdir_root="{tmp / "work"}"',
        'sandbox.mode="local"',
        "sandbox.local_allow_bypass=true",
        f'claude.bin="{FAKE}"',
        "build.max_parallel=3",
        "qa.max_parallel=3",
        "build.prepare.timeout_minutes=2",
        "build.build.timeout_minutes=2",
        "qa.evaluate.timeout_minutes=2",
        "qa.plan.timeout_minutes=2",
        "qa.calibrate.timeout_minutes=2",
        "harness.acceptance_timeout_minutes=3",
        "harness.perf_timeout_minutes=3",
        *extra,
    ])


@unittest.skipUnless(FAKE.exists(), "tests/fake_claude.py missing")
class EndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-e2e-"))
        self.env = mock.patch.dict(os.environ, {
            "FAKE_CLAUDE_SCENARIOS": "python=good,go=buggy,rust=nodelivery",
            "FAKE_CLAUDE_LOG": str(self.tmp / "fake_claude.jsonl"),
            "HARNESS_PERF_SCALE": "0.005",
        })
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _quiet(self, fn, *a, **kw):
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            return fn(*a, **kw)

    def test_full_pipeline(self) -> None:
        cfg = _cfg(self.tmp)
        layout = self._quiet(build.create_run, cfg, "smoke-wordfreq", ["python", "go", "rust"],
                             run_id="e2e")
        statuses = self._quiet(build.run_builds, cfg, layout)
        self.assertEqual(statuses["python"], "succeeded")
        self.assertEqual(statuses["go"], "succeeded")      # buggy, but it delivers
        self.assertEqual(statuses["rust"], "failed")       # no delivery.json

        # Information barrier: builders never see hidden QA material.
        for tech in ("python", "go", "rust"):
            ws = layout.delivered_workspace(tech)
            self.assertIsNotNone(ws)
            self.assertFalse((ws / "qa_notes.md").exists())
            self.assertFalse((ws / "harness").exists())
            self.assertTrue(str(ws).startswith(str(self.tmp / "work")), "local work dirs live outside the repo")
            self.assertTrue(layout.build_transcript(tech, "build").exists())
        b = util.read_json(layout.build_json("python"))
        self.assertGreater(b["totals"]["total_cost_usd"], 0)
        self.assertEqual([p["name"] for p in b["phases"]], ["prepare", "build"])
        self.assertIn("wordfreq-notes", b["extensions"]["skills_added"])

        result = self._quiet(qa.run_qa, cfg, layout)
        self.assertTrue(Path(result["report"]).exists(), result)

        # The spec ships a harness, so planning is skipped and the real smoke harness ran.
        summary_py = util.read_json(layout.harness_results("python") / "summary.json")
        summary_go = util.read_json(layout.harness_results("go") / "summary.json")
        self.assertEqual(summary_py["build"]["exit_code"], 0)
        acc_py, acc_go = summary_py["acceptance"], summary_go["acceptance"]
        self.assertGreater(acc_py["total"], 5)
        self.assertEqual(acc_py["passed"], acc_py["total"], "reference-quality fake delivery passes everything")
        self.assertLess(acc_go["passed"], acc_go["total"], "buggy delivery fails some tests")

        for tech in ("python", "go"):
            self.assertTrue(layout.scorecard(tech).exists(), tech)
        self.assertTrue(layout.calibration_json().exists())

        scores = util.read_json(layout.scores_json)
        self.assertTrue(scores["calibrated"])
        self.assertEqual(scores["ranking"][0], "python")
        self.assertEqual(scores["ranking"][-1], "rust")
        dp = scores["default_profile"]
        for tech in ("python", "go", "rust"):
            self.assertIn(tech, scores["technologies"])
            self.assertIsNotNone(scores["technologies"][tech]["overall"][dp])

        report_md = (layout.report_dir / "report.md").read_text(encoding="utf-8")
        for needle in ("python", "go", "rust", "Token cost", "Robustness"):
            self.assertIn(needle, report_md)

        # Re-scoring and re-reporting are idempotent and free.
        self._quiet(cli.main, ["score", "e2e", *sum((["--set", o] for o in _overrides(self.tmp)), [])])
        self._quiet(cli.main, ["report", "e2e", *sum((["--set", o] for o in _overrides(self.tmp)), [])])
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            cli.main(["list", *sum((["--set", o] for o in _overrides(self.tmp)), [])])
        self.assertIn("e2e", out.getvalue())

    def test_generated_harness_path(self) -> None:
        """--regenerate-harness: QA phase A (plan) writes the harness from the spec."""
        cfg = _cfg(self.tmp, "qa.run_calibration=false")
        layout = self._quiet(build.create_run, cfg, "smoke-wordfreq", ["python"], run_id="e2e-plan")
        self._quiet(build.run_builds, cfg, layout)
        result = self._quiet(qa.run_qa, cfg, layout, regenerate_harness=True)
        self.assertTrue(result["ok"], result)
        plan_out = layout.qa_plan_out()
        self.assertTrue((plan_out / "TEST_PLAN.md").exists())
        self.assertTrue((plan_out / "harness" / "run_acceptance.sh").exists())
        self.assertTrue(layout.scorecard("python").exists())
        # Information barrier: the plan session's cwd holds the spec, never an implementation.
        plan_work = layout.qa_plan_work("local")
        self.assertTrue((plan_work / "SPEC.md").exists())
        self.assertTrue((plan_work / "qa_notes.md").exists())
        found = [p for p in plan_work.rglob("delivery.json")]
        self.assertEqual(found, [], "plan phase must not see any delivery")
        self.assertFalse((plan_work / "subject").exists())

    def test_local_mode_requires_opt_in(self) -> None:
        cfg = _cfg(self.tmp, "sandbox.local_allow_bypass=false")
        layout = self._quiet(build.create_run, cfg, "smoke-wordfreq", ["python"], run_id="e2e-refuse")
        statuses = self._quiet(build.run_builds, cfg, layout)
        self.assertNotEqual(statuses.get("python"), "succeeded")
        self.assertIsInstance(RunLayout(cfg, "e2e-refuse").load_run(), dict)


def _docker_image_available(image: str = "agentic-bench:latest") -> bool:
    import subprocess
    try:
        if subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode != 0:
            return False
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(FAKE.exists() and _docker_image_available(), "docker or agentic-bench:latest unavailable")
class DockerEndToEndTest(unittest.TestCase):
    """Build + QA (harness inside containers, evaluate, calibrate) in docker mode with
    fake_claude.py running inside the containers."""

    def test_docker_pipeline(self) -> None:
        import subprocess
        from agentic_bench import config
        tmp = Path(tempfile.mkdtemp(prefix="abench-dk-e2e-"))
        try:
            plugins = tmp / "plugins"
            for name in ("builder-toolkit", "qa-toolkit"):
                shutil.copytree(config.PLUGINS_DIR / name, plugins / name,
                                ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy2(FAKE, plugins / "fake_claude.py")
            cfg = load_config(overrides=[
                f'paths.runs_dir="{tmp / "runs"}"', 'sandbox.mode="docker"',
                "sandbox.cpus=2", 'sandbox.memory="2g"',
                'sandbox.pass_env=["FAKE_CLAUDE_SCENARIOS", "HARNESS_PERF_SCALE"]',
                f'claude.bin="{config.CONTAINER_PLUGINS_DIR}/fake_claude.py"',
                "build.max_parallel=2", "qa.max_parallel=2",
            ])
            env = {"FAKE_CLAUDE_SCENARIOS": "python=good,go=buggy", "HARNESS_PERF_SCALE": "0.005"}
            with mock.patch.object(config, "PLUGINS_DIR", plugins), \
                    mock.patch.object(config, "BUILDER_TOOLKIT", plugins / "builder-toolkit"), \
                    mock.patch.object(config, "QA_TOOLKIT", plugins / "qa-toolkit"), \
                    mock.patch.object(config, "HARNESS_LIB", plugins / "qa-toolkit" / "harness_lib"), \
                    mock.patch.dict(os.environ, env):
                with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                    layout = build.create_run(cfg, "smoke-wordfreq", ["python", "go"], run_id="dk")
                    statuses = build.run_builds(cfg, layout)
                    result = qa.run_qa(cfg, layout)
            self.assertEqual(statuses, {"python": "succeeded", "go": "succeeded"})
            self.assertTrue(result["ok"], result)
            acc_py = util.read_json(layout.harness_results("python") / "summary.json")["acceptance"]
            acc_go = util.read_json(layout.harness_results("go") / "summary.json")["acceptance"]
            self.assertEqual(acc_py["passed"], acc_py["total"])
            self.assertLess(acc_go["passed"], acc_go["total"])
            scores = util.read_json(layout.scores_json)
            self.assertEqual(scores["ranking"], ["python", "go"])
            self.assertTrue(scores["calibrated"])
            ps = subprocess.run(["docker", "ps", "-a", "-q", "-f", "name=abench-dk-"],
                                capture_output=True, text=True)
            self.assertEqual(ps.stdout.strip(), "", "containers removed")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _overrides(tmp: Path) -> list[str]:
    return [f'paths.runs_dir="{tmp / "runs"}"', f'paths.local_workdir_root="{tmp / "work"}"']


if __name__ == "__main__":
    unittest.main()
