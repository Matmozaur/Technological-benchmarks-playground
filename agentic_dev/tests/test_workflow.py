"""End-to-end test of the workflow helper (no model calls): the subagents are simulated.

init -> (simulated builders copy fixture deliveries) -> record-build -> qa-start ->
harness (local sandbox) -> eval-prepare -> (simulated evaluators write scorecards)
-> eval-done (with one repair round) -> calibrate -> finalize.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from agentic_bench import cli, config, util, workflow  # noqa: E402
from agentic_bench.config import load_config  # noqa: E402
from agentic_bench.scoring import load_rubric, qa_categories  # noqa: E402

FIXTURES = HERE / "fixtures" / "subjects"


def _cfg(tmp: Path) -> dict:
    return load_config(overrides=[f'paths.runs_dir="{tmp / "runs"}"', f'paths.work_dir="{tmp / "work"}"',
                                  'sandbox.mode="local"'])


def _card(tech: str, req_ids: list[str], cats: list[str], score: float, status: str = "pass") -> dict:
    return {
        "schema_version": "1.0", "technology": tech, "summary": f"{tech} delivery.",
        "requirements": [{"id": r, "status": status, "evidence": "harness"} for r in req_ids],
        "tests_performed": [{"name": "empty stdin", "kind": "invalid_input", "result": "pass"}],
        "issues": [],
        "extensibility_probe": {"attempted": True, "succeeded": True, "summary": "done",
                                "difficulty": "easy"},
        "scores": {c: {"score": score, "confidence": "medium", "justification": "evidence based",
                       "evidence": ["evidence/x.log"]} for c in cats},
        "strengths": ["s"], "weaknesses": ["w"],
    }


def _cli(*argv: str) -> dict:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(list(argv))
    out = json.loads(buf.getvalue())
    if code != 0:
        raise AssertionError(f"exit {code}: {out}")
    return out


class WorkflowEndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-wf-"))
        self.cfg = _cfg(self.tmp)
        self.base = ["--set", f'paths.runs_dir="{self.tmp / "runs"}"', "--set",
                     f'paths.work_dir="{self.tmp / "work"}"', "--set", 'sandbox.mode="local"']

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_full_workflow(self) -> None:
        run = _cli(*self.base, "init", "--spec", "smoke-wordfreq", "--tech", "python", "go",
                   "--model", "haiku", "--run-id", "wf")
        self.assertEqual(run["run_id"], "wf")
        techs = {t["id"]: t for t in run["technologies"]}
        self.assertEqual(set(techs), {"python", "go"})
        for t in techs.values():
            ws, brief = Path(t["workspace"]), Path(t["brief"])
            self.assertTrue(str(ws).startswith(str(self.tmp / "work")))
            self.assertTrue((ws / "SPEC.md").is_file())
            self.assertFalse((ws / "qa_notes.md").exists())
            self.assertFalse((ws / "harness").exists())
            text = brief.read_text(encoding="utf-8")
            self.assertNotIn("{{", text)
            self.assertIn(t["id"], text)
            self.assertIn(f"WORKSPACE: {ws}", t["agent_prompt"])
            self.assertIn(f"BRIEF: {brief}", t["agent_prompt"])
        # Identical prompts apart from the technology.
        norm = {k: v["agent_prompt"].replace(k, "T").replace(techs[k]["label"], "L") for k, v in techs.items()}
        self.assertEqual(norm["python"], norm["go"])

        # Simulated builders: python delivers the reference, go the buggy one.
        for tech, fixture in (("python", "wordfreq_ref"), ("go", "wordfreq_buggy")):
            util.copy_tree(FIXTURES / fixture, Path(techs[tech]["workspace"]))
        rec = _cli(*self.base, "record-build", "wf", "python", "--tokens", "100000",
                   "--tool-uses", "80", "--duration-ms", "600000", "--model", "haiku")
        self.assertEqual(rec["status"], "succeeded", rec)
        rec = _cli(*self.base, "record-build", "wf", "go", "--tokens", "400000",
                   "--tool-uses", "200", "--duration-ms", "1200000")
        self.assertIn(rec["status"], ("succeeded", "failed"))
        build = util.read_json(self.tmp / "runs" / "wf" / "builds" / "python" / "build.json")
        self.assertEqual(build["totals"]["total_tokens"], 100000)
        self.assertEqual(build["totals"]["wall_clock_s"], 600)

        plan = _cli(*self.base, "qa-start", "wf", "--model", "sonnet")
        self.assertFalse(plan["needed"])       # smoke-wordfreq ships its harness
        self.assertTrue(plan["ready"])

        with mock.patch.dict("os.environ", {"HARNESS_PERF_SCALE": "0.005"}):
            h = _cli(*self.base, "harness", "wf")
        self.assertEqual(h["mode"], "local")
        py_acc, go_acc = h["results"]["python"]["acceptance"], h["results"]["go"]["acceptance"]
        p, t = map(int, py_acc.split("/"))
        self.assertEqual(p, t, h)
        p, t = map(int, go_acc.split("/"))
        self.assertLess(p, t, h)

        rubric = load_rubric(self.cfg)
        cats = [c["id"] for c in qa_categories(rubric)]
        req_ids = [r["id"] for r in util.read_json(self.tmp / "runs" / "wf" / "run.json")["spec"]["requirements"]]
        for tech, score in (("python", 8.0), ("go", 4.0)):
            ev = _cli(*self.base, "eval-prepare", "wf", tech)
            qdir = Path(ev["dir"])
            brief = Path(ev["brief"]).read_text(encoding="utf-8")
            self.assertNotIn("{{", brief)
            self.assertIn("harness", brief)
            for name in ("subject", "probe", "harness", "harness_results", "SPEC.md", "qa_notes.md",
                         "TEST_PLAN.md", "CHANGE_REQUEST.md", "build_metrics.json", "rubric/RUBRIC.md"):
                self.assertTrue((qdir / name).exists(), f"{tech}: {name}")
            if tech == "go":       # first attempt invalid -> repair message
                util.write_json(qdir / "scorecard.json", {"technology": "go"})
                done = _cli(*self.base, "eval-done", "wf", tech, "--tokens", "5000", "--attempt", "0")
                self.assertEqual(done["status"], "needs_repair")
                self.assertIn("repair_message", done)
                self.assertNotIn("{{", done["repair_message"])
            util.write_json(qdir / "scorecard.json", _card(tech, req_ids, cats, score,
                                                           "pass" if tech == "python" else "partial"))
            (qdir / "QA_REPORT.md").write_text(f"# {tech}\n", encoding="utf-8")
            done = _cli(*self.base, "eval-done", "wf", tech, "--tokens", "9000", "--attempt", "1")
            self.assertEqual(done["status"], "succeeded", done)
            out = self.tmp / "runs" / "wf" / "qa" / tech
            for name in ("scorecard.json", "QA_REPORT.md", "qa.json", "probe_diff.json",
                         "harness_results/summary.json"):
                self.assertTrue((out / name).exists(), f"{tech}: runs/.../{name}")

        cal = _cli(*self.base, "calibrate-prepare", "wf")
        self.assertTrue(cal["needed"])
        self.assertEqual(sorted(cal["technologies"]), ["go", "python"])
        cdir = Path(cal["dir"])
        self.assertTrue(str(cdir).startswith(str(self.tmp / "work")))
        self.assertTrue((cdir / "scorecards" / "go.json").is_file())
        self.assertFalse((cdir / "subject").exists())
        util.write_json(cdir / "calibration.json", {"adjustments": [], "notes": "consistent"})
        self.assertTrue(_cli(*self.base, "calibrate-done", "wf")["ok"])

        fin = _cli(*self.base, "finalize", "wf")
        self.assertEqual(fin["ranking"][0], "python")
        self.assertTrue(Path(fin["report"]).is_file())
        status = _cli(*self.base, "status", "wf")
        self.assertEqual(status["technologies"]["python"]["qa"], "succeeded")
        self.assertTrue(status["scores"])

    def test_init_errors(self) -> None:
        with self.assertRaises(workflow.WorkflowError):
            workflow.init_run(self.cfg, "smoke-wordfreq", [])
        workflow.init_run(self.cfg, "smoke-wordfreq", ["python"], run_id="dup")
        with self.assertRaises(workflow.WorkflowError):
            workflow.init_run(self.cfg, "smoke-wordfreq", ["python"], run_id="dup")
        with self.assertRaises(workflow.WorkflowError):
            workflow.record_build(self.cfg, "dup", "rust", agent_status="completed")

    def test_failed_builder_is_recorded(self) -> None:
        workflow.init_run(self.cfg, "smoke-wordfreq", ["python"], run_id="f")
        res = workflow.record_build(self.cfg, "f", "python", agent_status="max_turns")
        self.assertEqual(res["status"], "budget_exceeded")
        self.assertFalse(res["delivery_valid"])


class TemplatesTest(unittest.TestCase):
    def test_every_template_renders_without_session_leftovers(self) -> None:
        names = sorted(p.name for p in config.PROMPTS_DIR.glob("*.md") if p.name != "README.md")
        self.assertEqual(len(names), 9, names)
        mapping = {k: "x" for k in ("TECH_ID", "TECH_LABEL", "TECH_HINTS", "RUN_ID", "SANDBOX_NOTES",
                                    "HAS_QA_NOTES", "CATEGORIES", "REQUIREMENT_IDS", "HARNESS_SUMMARY",
                                    "TECHNOLOGIES", "MAX_DELTA", "ERRORS", "SPEC_NAME")}
        for name in names:
            text = workflow.render([name], mapping)
            for stale in ("CLAUDE.md", "toolkit:", "claude -p", "phase 2 resumes"):
                self.assertNotIn(stale, text, f"{name} mentions {stale!r}")


if __name__ == "__main__":
    unittest.main()
