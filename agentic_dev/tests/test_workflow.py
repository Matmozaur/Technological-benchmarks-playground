"""End-to-end workflow through the CLI with simulated subagents (no model calls):
init -> builders (fixtures copied in) -> record-build -> qa-prepare -> evaluators
(scorecards written by the test) -> qa-record (incl. a repair round) -> finalize."""
from __future__ import annotations

import contextlib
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


def needs_spec(*names: str):
    """Specs are local-only (not versioned unless opted in): skip when one is absent."""
    missing = [n for n in names if not (ROOT / "specs" / n / "SPEC.md").is_file()]
    return unittest.skipIf(missing, f"spec not present locally: {', '.join(missing)}")


def card(tech: str, score: float) -> dict:
    return {"technology": tech, "summary": f"{tech}: simulated verdict.",
            "scores": {c: {"score": score, "justification": "simulated"} for c in
                       ("correctness", "robustness", "performance", "design")},
            "issues": [{"severity": "minor", "category": "design", "title": "x", "evidence": "README.md:1"}]}


class WorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-wf-"))
        self.sets = ["--set", f'paths.runs_dir="{self.tmp / "runs"}"', "--set", f'paths.work_dir="{self.tmp / "work"}"',
                     "--set", "harness.perf_scale=0.01", "--set", f'paths.transcripts_dir="{self.tmp / "transcripts"}"']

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

    def transcript(self, prompt: str, output: int) -> None:
        """Stand-in for the transcript Claude Code writes for a builder."""
        d = self.tmp / "transcripts" / "project" / "session" / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        usage = {"input_tokens": 0, "cache_read_input_tokens": 100_000, "output_tokens": output}
        entries = [{"type": "user", "timestamp": "2026-01-01", "message": {"content": prompt}},
                   {"type": "assistant", "message": {"id": "m1", "model": "claude-sonnet-5-6", "usage": usage}}]
        (d / f"agent-{output}.jsonl").write_text("\n".join(map(json.dumps, entries)))

    @needs_spec("smoke-wordfreq")
    def test_full_run(self) -> None:
        init = self.cli("init", "--spec", "smoke-wordfreq", "--tech", "python", "go", "--run-id", "r1")
        self.assertEqual([t["id"] for t in init["technologies"]], ["python", "go"])
        self.assertEqual((init["builder_model"], init["builder_effort"]), ("sonnet", "medium"))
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
        rec = self.cli("record-build", "r1", "python", "--tokens", "200000", "--tool-uses", "80",
                       "--duration-ms", "600000", "--model-id", "claude-sonnet-5-6")
        self.assertEqual((rec["status"], rec["model_id"]), ("succeeded", "claude-sonnet-5-6"))
        self.assertIn("no transcript", rec["usage"])
        self.transcript(py["agent_prompt"], 50_000)
        again = self.cli("remeasure", "r1")["technologies"]
        self.assertEqual([(t["technology"], t["usage"]["total"], t["usage"]["cost_usd"]) for t in again],
                         [("python", 150_000, 0.51)])
        bad = self.cli("record-build", "r1", "go", "--status", "failed", "--tokens", "90000")
        self.assertEqual(bad["status"], "failed")
        self.assertIn("README.md", " ".join(bad["delivery_problems"]))

        prep = self.cli("qa-prepare", "r1", "--effort", "high")
        self.assertEqual((prep["qa_model"], prep["qa_effort"]), ("opus", "high"))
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
        self.assertTrue(self.cli("qa-record", "r1", "python", "--tokens", "50000",
                                 "--model-id", "MODEL_ID: claude-opus-5-5")["ok"])
        qa_go = qa_py.parent / "go"
        (qa_go / "scorecard.json").write_text(json.dumps(card("go", 1)))
        rec = self.cli("qa-record", "r1", "go", "--model-id", "unknown")
        self.assertTrue(rec["ok"])
        self.assertIsNone(rec["model_id"])

        fin = self.cli("finalize", "r1")
        self.assertNotIn("ranking", fin)
        self.assertEqual(fin["best_per_metric"]["Shared acceptance tests passed"], ["python"])
        self.assertEqual(set(fin["charts"]), {"correctness", "qa", "agent", "performance", "cost_vs_correctness",
                                              "cost_vs_qa", "time_vs_correctness", "time_vs_qa"})
        report = Path(fin["report"]).read_text()
        self.assertIn("## Task\n\n**wordfreq — word frequency counter (smoke spec)**", report)
        self.assertIn("| QA score (weighted) |", report)
        self.assertIn("# smoke-wordfreq: r1", report)
        self.assertIn("Builder model: **sonnet** (`claude-sonnet-5-6 (not reported by 1)`), effort **medium**", report)
        self.assertIn("QA model: **opus** (`claude-opus-5-5 (not reported by 1)`), effort **high**", report)
        html = Path(fin["report_html"]).read_text()
        self.assertIn("Builder model <b>sonnet</b> (<code>claude-sonnet-5-6 (not reported by 1)</code>), "
                      "effort <b>medium</b>", html)
        self.assertIn("charts/correctness.svg", report)
        self.assertIn("<svg", Path(fin["report_html"]).read_text())
        runs = self.tmp / "runs" / "r1"
        for rel in ("run.json", "results.json", "report.md", "report.html", "charts/qa.svg", "builds/python/build.json",
                    "qa/python/scorecard.json", "qa/python/qa.json", "qa/python/harness_results/summary.json",
                    "qa/python/harness_results/acceptance.json"):
            self.assertTrue((runs / rel).is_file(), rel)
        results = json.loads((runs / "results.json").read_text())
        self.assertEqual(results["builder_model_ids"], {"python": "claude-sonnet-5-6", "go": None})
        self.assertEqual(results["qa_model_ids"], {"python": "claude-opus-5-5", "go": None})
        self.assertEqual((results["builder_effort"], results["qa_effort"]), ("medium", "high"))
        build_py = json.loads((runs / "builds" / "python" / "build.json").read_text())
        self.assertEqual((build_py["model"], build_py["model_id"], build_py["effort"]),
                         ("sonnet", "claude-sonnet-5-6", "medium"))
        qa_json = json.loads((runs / "qa" / "python" / "qa.json").read_text())
        self.assertEqual((qa_json["model"], qa_json["model_id"], qa_json["effort"]), ("opus", "claude-opus-5-5", "high"))
        rate = next(m for m in results["metrics"] if m["id"] == "acceptance_pass_rate")
        self.assertEqual(rate["values"]["python"], 100.0)
        self.assertEqual(rate["values"]["go"], 0.0)      # its clean rebuild failed

        st = self.cli("status", "r1")
        self.assertEqual((st["builder_effort"], st["qa_effort"]), ("medium", "high"))
        self.assertEqual({r["technology"]: r["builder_model_id"] for r in st["technologies"]},
                         {"python": "claude-sonnet-5-6", "go": None})
        self.assertEqual({r["technology"]: r["qa"] for r in st["technologies"]}, {"python": "succeeded", "go": "succeeded"})
        self.assertEqual(self.cli("list")["runs"][0], {"run_id": "r1", "spec": "smoke-wordfreq",
                                                       "technologies": ["python", "go"], "reported": True})
        self.assertIn("error", self.cli("status", "nope", expect=2))

    @needs_spec("smoke-wordfreq")
    def test_repeat_creates_a_series(self) -> None:
        out = self.cli("init", "--spec", "smoke-wordfreq", "--tech", "python", "go", "--run-id", "s", "--repeat", "2")
        self.assertEqual((out["series"], [r["run_id"] for r in out["runs"]]), ("s", ["s-r1", "s-r2"]))
        prompts = {t["agent_prompt"] for r in out["runs"] for t in r["technologies"]}
        self.assertEqual(len(prompts), 4)                           # four separate workspaces
        self.assertEqual([r["series"] for r in self.cli("list")["runs"]], ["s", "s"])
        self.assertIn("exists", self.cli("init", "--spec", "smoke-wordfreq", "--tech", "go", "--run-id", "s",
                                         "--repeat", "3", expect=2)["error"])
        self.assertIn("finalize", self.cli("spread", "s", expect=2)["error"])

    @needs_spec("meeting-rooms")
    def test_open_interface(self) -> None:
        """meeting-rooms: the evaluator's adapter comes first, then the helper runs the suites."""
        init = self.cli("init", "--spec", "meeting-rooms", "--tech", "python", "go", "--run-id", "r3")
        ws = Path(init["technologies"][0]["workspace"])
        spec_md = (ws / "SPEC.md").read_text()
        self.assertEqual({p.name for p in ws.iterdir()} - {".git", ".gitignore"}, {"SPEC.md"})
        brief = Path(init["technologies"][0]["agent_prompt"].split("BRIEF: ")[1].split("\n")[0]).read_text()
        for leak in ("HR-1", "HIDDEN", "implied", "adapter"):
            self.assertNotIn(leak, spec_md)
            self.assertNotIn(leak, brief)
        run = json.loads((self.tmp / "runs" / "r3" / "run.json").read_text())
        self.assertIn("HR-1", [r["id"] for r in run["spec"]["hidden_requirements"]])
        self.build(ws, "meetingrooms_ref")
        self.cli("record-build", "r3", "python")
        self.cli("record-build", "r3", "go", "--status", "failed")
        self.assertIn("error", self.cli("qa-harness", "r3", expect=2))       # not prepared yet

        by = {t["id"]: t for t in self.cli("qa-prepare", "r3")["technologies"]}
        self.assertEqual([(by[t]["needs_adapter"], by[t]["acceptance"]) for t in ("python", "go")],
                         [(True, None), (False, "0/0")])
        qa = self.tmp / "work" / "r3" / "qa" / "python"
        self.assertIn("ADAPTER READY", (qa / "BRIEF.md").read_text())
        self.assertNotIn("ADAPTER READY", (qa.parent / "go" / "BRIEF.md").read_text())
        self.assertIsNone(self._rate("r3", "python"))                        # pending is not 0 %

        missing = self.cli("qa-harness", "r3")["technologies"]
        self.assertEqual([(t["id"], t["ok"]) for t in missing], [("python", False)])
        shutil.copy2(ROOT / "tests" / "fixtures" / "adapters" / "meetingrooms_ref.py", qa / "adapter.py")
        done = self.cli("qa-harness", "r3")["technologies"][0]
        passed, total = map(int, done["acceptance"].split("/"))
        self.assertTrue(done["ok"])
        self.assertEqual(passed, total)
        self.assertGreater(total, 40)
        self.assertTrue((self.tmp / "runs" / "r3" / "qa" / "python" / "harness_results" / "adapter.py").is_file())
        self.assertEqual((self._rate("r3", "python"), self._rate("r3", "go")), (100.0, 0.0))
        self.assertIn("implied requirements", (self.tmp / "runs" / "r3" / "report.html").read_text())

        # measuring a graded build again keeps its grade
        (qa / "scorecard.json").write_text(json.dumps(card("python", 8)))
        self.cli("qa-record", "r3", "python")
        self.assertTrue(self.cli("qa-harness", "r3", "--tech", "python", "--refresh-harness")["technologies"][0]["ok"])
        run = json.loads((self.tmp / "runs" / "r3" / "run.json").read_text())
        self.assertEqual((run["qa"]["status"]["python"], len(run["harness_refreshed"])), ("succeeded", 1))
        warnings = " ".join(self.cli("finalize", "r3")["warnings"])
        self.assertIn("python: tests and performance were measured again after grading", warnings)

    def _rate(self, run_id: str, tech: str):
        self.cli("finalize", run_id)
        results = json.loads((self.tmp / "runs" / run_id / "results.json").read_text())
        return next(m for m in results["metrics"] if m["id"] == "acceptance_pass_rate")["values"][tech]

    @needs_spec("smoke-wordfreq")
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

    @needs_spec("log-analyzer")
    def test_unknown_spec_and_duplicate_tech(self) -> None:
        self.assertIn("error", self.cli("init", "--spec", "nope", "--tech", "python", expect=2))
        self.assertIn("duplicate", self.cli("init", "--spec", "log-analyzer", "--tech", "go", "Go", expect=2)["error"])

    @needs_spec("smoke-wordfreq")
    def test_effort_and_model_id(self) -> None:
        cfg = cli.load_config(overrides=self.sets[1::2])
        self.assertEqual(workflow.resolve_effort(cfg, "build", None), "medium")
        self.assertEqual(workflow.resolve_effort(cfg, "qa", "xhigh"), "xhigh")
        with self.assertRaises(workflow.WorkflowError):
            workflow.resolve_effort(cfg, "build", "turbo")
        with self.assertRaises(SystemExit):
            with redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cli.main([*self.sets, "init", "--spec", "smoke-wordfreq", "--tech", "go", "--effort", "turbo"])
        clean = workflow.clean_model_id
        self.assertEqual(clean("claude-sonnet-5-6"), "claude-sonnet-5-6")
        self.assertEqual(clean("MODEL_ID: `claude-opus-4-6[1m]`"), "claude-opus-4-6[1m]")
        for missing in (None, "", "unknown", "two words", "x" * 200):
            self.assertIsNone(clean(missing), missing)

    def test_templates_render_with_their_placeholders(self) -> None:
        builder = workflow.render("builder.md", {k: "X" for k in ("TECH_LABEL", "TECH_HINTS", "WORKSPACE", "REPO", "ENVIRONMENT")})
        qa = workflow.render("qa.md", {k: "X" for k in ("TECH_LABEL", "WORKSPACE", "CATEGORIES", "HARNESS_SUMMARY", "SPEC_NOTES")})
        for text in (builder, qa):
            self.assertNotIn("{{", text)
        with self.assertRaises(Exception):
            workflow.render("qa.md", {})


if __name__ == "__main__":
    unittest.main()
