"""End-to-end workflow through the CLI with simulated subagents (no model calls):
init -> builders (fixtures copied in) -> record-build -> qa-prepare -> evaluators
(scorecards written by the test) -> qa-record (incl. a repair round) -> finalize."""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from agentic_bench import cli, workflow

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "subjects"
PROMPTS = ROOT / "prompts"


def card(tech: str, score: float) -> dict:
    return {"technology": tech, "summary": f"{tech}: simulated verdict.",
            "scores": {c: {"score": score, "justification": "simulated"} for c in
                       ("correctness", "robustness", "performance", "design")},
            "issues": [{"severity": "minor", "category": "design", "title": "x", "evidence": "README.md:1"}]}


class WorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-wf-"))
        self.sets = ["--set", f'paths.runs_dir="{self.tmp / "runs"}"', "--set", f'paths.work_dir="{self.tmp / "work"}"',
                     "--set", "harness.perf_scale=0.01"]

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *args: str, expect: int = 0) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([*self.sets, *args])
        self.assertEqual(rc, expect, buf.getvalue())
        return json.loads(buf.getvalue())

    def build(self, ws: Path, fixture: str) -> None:
        """Stand-in for a bench-builder: put a delivery into the workspace."""
        shutil.copytree(FIXTURES / fixture, ws, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for s in (ws / "scripts").glob("*.sh"):
            s.chmod(0o755)

    def test_full_run(self) -> None:
        init = self.cli("init", "--spec", "smoke-wordfreq", "--tech", "python", "go", "--run-id", "r1")
        self.assertEqual([t["id"] for t in init["technologies"]], ["python", "go"])
        py, go = init["technologies"]
        ws = Path(py["workspace"])
        self.assertTrue((ws / "SPEC.md").is_file())
        self.assertFalse((ws / "harness").exists())
        self.assertTrue(py["agent_prompt"].startswith(f"WORKSPACE: {ws}\nBRIEF: "))
        brief = Path(py["agent_prompt"].split("BRIEF: ")[1].split("\n")[0]).read_text()
        self.assertNotIn("{{", brief)
        self.assertIn("Python", brief)
        self.cli("init", "--spec", "smoke-wordfreq", "--tech", "python", "--run-id", "r1", expect=2)

        self.build(ws, "wordfreq_ref")
        self.assertEqual(self.cli("record-build", "r1", "python", "--tokens", "200000", "--tool-uses", "80",
                                  "--duration-ms", "600000")["status"], "succeeded")
        bad = self.cli("record-build", "r1", "go", "--status", "failed", "--tokens", "90000")
        self.assertEqual(bad["status"], "failed")
        self.assertIn("README.md", " ".join(bad["delivery_problems"]))

        prep = self.cli("qa-prepare", "r1")
        by = {t["id"]: t for t in prep["technologies"]}
        self.assertTrue(by["python"]["clean_rebuild"])
        passed, total = map(int, by["python"]["acceptance"].split("/"))
        self.assertEqual(passed, total)
        self.assertFalse(by["go"]["clean_rebuild"])
        qa_py = Path(by["python"]["agent_prompt"].split("\n")[0].removeprefix("WORKSPACE: "))
        self.assertTrue((qa_py / "subject" / "scripts" / "run.sh").is_file())
        self.assertIn("passed", (qa_py / "BRIEF.md").read_text())

        # evaluator for python writes a broken card first, then repairs it
        broken = card("python", 8)
        broken["scores"].pop("design")
        (qa_py / "scorecard.json").write_text(json.dumps(broken))
        rec = self.cli("qa-record", "r1", "python")
        self.assertFalse(rec["ok"])
        self.assertIn("design", rec["repair_message"])
        (qa_py / "scorecard.json").write_text(json.dumps(card("python", 8)))
        self.assertTrue(self.cli("qa-record", "r1", "python", "--tokens", "50000")["ok"])
        qa_go = qa_py.parent / "go"
        (qa_go / "scorecard.json").write_text(json.dumps(card("go", 1)))
        self.assertTrue(self.cli("qa-record", "r1", "go")["ok"])

        fin = self.cli("finalize", "r1")
        self.assertNotIn("ranking", fin)
        self.assertEqual(fin["best_per_metric"]["Shared acceptance tests passed"], ["python"])
        self.assertEqual(set(fin["charts"]), {"correctness", "qa", "agent", "performance", "cost_vs_correctness"})
        report = Path(fin["report"]).read_text()
        self.assertIn("# smoke-wordfreq: r1", report)
        self.assertIn("charts/correctness.svg", report)
        self.assertIn("<svg", Path(fin["report_html"]).read_text())
        runs = self.tmp / "runs" / "r1"
        for rel in ("run.json", "results.json", "report.md", "report.html", "charts/qa.svg", "builds/python/build.json",
                    "qa/python/scorecard.json", "qa/python/qa.json", "qa/python/harness_results/summary.json",
                    "qa/python/harness_results/acceptance.json"):
            self.assertTrue((runs / rel).is_file(), rel)
        results = json.loads((runs / "results.json").read_text())
        rate = next(m for m in results["metrics"] if m["id"] == "acceptance_pass_rate")
        self.assertEqual(rate["values"]["python"], 100.0)
        self.assertEqual(rate["values"]["go"], 0.0)      # its clean rebuild failed

        st = self.cli("status", "r1")
        self.assertEqual({r["technology"]: r["qa"] for r in st["technologies"]}, {"python": "succeeded", "go": "succeeded"})
        self.assertEqual(self.cli("list")["runs"][0], {"run_id": "r1", "spec": "smoke-wordfreq",
                                                       "technologies": ["python", "go"], "reported": True})
        self.assertIn("error", self.cli("status", "nope", expect=2))

    def test_refresh_harness(self) -> None:
        self.cli("init", "--spec", "smoke-wordfreq", "--tech", "python", "--run-id", "r2")
        frozen = self.tmp / "runs" / "r2" / "spec"
        (frozen / "harness" / "stale.txt").write_text("old harness file")
        layout = workflow._layout(cli.load_config(overrides=self.sets[1::2]), "r2")
        note = workflow.refresh_harness(layout)
        self.assertIn("SPEC.md unchanged", note)
        self.assertFalse((frozen / "harness" / "stale.txt").exists())
        self.assertEqual(len(json.loads((frozen.parent / "run.json").read_text())["harness_refreshed"]), 1)
        (frozen / "SPEC.md").write_text("changed after the builds")
        with self.assertRaises(workflow.WorkflowError):
            workflow.refresh_harness(layout)

    def test_unknown_spec_and_duplicate_tech(self) -> None:
        self.assertIn("error", self.cli("init", "--spec", "nope", "--tech", "python", expect=2))
        self.assertIn("duplicate", self.cli("init", "--spec", "log-analyzer", "--tech", "go", "Go", expect=2)["error"])

    def test_templates_render_with_their_placeholders(self) -> None:
        builder = workflow.render("builder.md", {k: "X" for k in ("TECH_LABEL", "TECH_HINTS", "WORKSPACE", "REPO", "ENVIRONMENT")})
        qa = workflow.render("qa.md", {k: "X" for k in ("TECH_LABEL", "WORKSPACE", "CATEGORIES", "HARNESS_SUMMARY")})
        for text in (builder, qa):
            self.assertNotIn("{{", text)
        with self.assertRaises(Exception):
            workflow.render("qa.md", {})


if __name__ == "__main__":
    unittest.main()
