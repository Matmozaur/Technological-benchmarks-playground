"""qa.run_qa() orchestration (ARCHITECTURE.md §7) with run_claude / open_sandbox /
resolve_technology monkeypatched: a scripted fake writes the harness (plan), the
scorecard (evaluate, optionally invalid first to exercise the repair loop) and
calibration.json (calibrate). Temp prompt templates use every placeholder.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agentic_bench import config, qa, scoring, util  # noqa: E402
from agentic_bench.config import load_config  # noqa: E402
from agentic_bench.layout import RunLayout  # noqa: E402
from test_harness import LocalSandbox, write_harness, write_lib, write_subject  # noqa: E402

SPEC_MD = """# toy

## Interface

- **kind**: `cli`

## Requirements

- **FR-1** (MUST) Counts words.
- **FR-2** (SHOULD) Prints them.
"""
QA_NOTES = """# QA notes

## Edge cases
- empty input

## Change request (extensibility probe)
Add an `--exclude FILE` option.

## Other
nothing
"""
TEMPLATES = {
    "plan_CLAUDE.md.tmpl": "Plan run {{RUN_ID}} ({{SPEC_NAME}}). {{SANDBOX_NOTES}} qa_notes={{HAS_QA_NOTES}}\n",
    "plan.md": "Write the shared harness for {{RUN_ID}}; requirements {{REQUIREMENT_IDS}}.\n",
    "evaluate_CLAUDE.md.tmpl": ("QA of {{TECH_ID}} ({{TECH_LABEL}}) in {{RUN_ID}}\n{{SANDBOX_NOTES}}\n"
                                "{{CATEGORIES}}\nRequirements: {{REQUIREMENT_IDS}}\n{{HARNESS_SUMMARY}}\n"),
    "evaluate.md": "Evaluate {{TECH_ID}}. Harness:\n{{HARNESS_SUMMARY}}\n",
    "repair.md": "Your scorecard.json for {{TECH_ID}} is invalid:\n{{ERRORS}}\nFix it.\n",
    "calibrate.md": "Calibrate {{RUN_ID}}: {{TECHNOLOGIES}}\n{{CATEGORIES}}\nmax delta {{MAX_DELTA}}\n",
}


class FakeClaude:
    """Scripted stand-in for claude_runner.run_claude (same keyword signature)."""

    def __init__(self, qa_ids, req_ids, *, invalid_first=(), always_invalid=()):
        self.qa_ids, self.req_ids = qa_ids, req_ids
        self.invalid_first, self.always_invalid = set(invalid_first), set(always_invalid)
        self.calls: list[dict] = []
        self._lock = threading.Lock()

    def card(self, tech, invalid):
        scores = {c: {"score": 7.0 if tech == "alpha" else 5.0, "confidence": "medium",
                      "justification": "evidence-based", "evidence": ["evidence/run.log"]}
                  for c in self.qa_ids}
        if invalid:
            scores.pop(self.qa_ids[0])
        return {
            "schema_version": "1.0", "technology": tech, "summary": f"{tech} is fine.",
            "requirements": [{"id": r, "status": "pass", "evidence": "harness"} for r in self.req_ids],
            "tests_performed": [{"name": "empty input", "kind": "invalid_input", "result": "pass"}],
            "issues": [], "harness_disputes": [],
            "extensibility_probe": {"attempted": True, "succeeded": True, "summary": "added it",
                                    "difficulty": "easy"},
            "scores": scores, "strengths": ["s"], "weaknesses": ["w"],
        }

    def __call__(self, cfg, sandbox, *, prompt, role, phase, model, plugin, max_turns, max_budget_usd,
                 timeout_s, transcript_path, tech=None, session_id=None, resume=None, effort="",
                 extra_env=None, enforce_delivery=False):
        wd = Path(sandbox.workdir)
        claude_md = (wd / "CLAUDE.md").read_text(encoding="utf-8") if (wd / "CLAUDE.md").exists() else ""
        with self._lock:
            self.calls.append({"phase": phase, "tech": tech, "role": role, "plugin": plugin,
                               "model": model, "session_id": session_id, "resume": resume,
                               "prompt": prompt, "claude_md": claude_md, "workdir": wd,
                               "max_turns": max_turns, "timeout_s": timeout_s,
                               "transcript": Path(transcript_path)})
        Path(transcript_path).parent.mkdir(parents=True, exist_ok=True)
        Path(transcript_path).write_text('{"type": "result"}\n', encoding="utf-8")
        if phase == "plan":
            (wd / "TEST_PLAN.md").write_text("# plan\n", encoding="utf-8")
            (wd / "CHANGE_REQUEST.md").write_text("# CR\nAdd --exclude\n", encoding="utf-8")
            write_harness(wd / "harness")          # leaves a stale harness_lib behind on purpose
        elif phase == "evaluate":
            invalid = tech in self.always_invalid or (tech in self.invalid_first and resume is None)
            util.write_json(wd / "scorecard.json", self.card(tech, invalid))
            (wd / "QA_REPORT.md").write_text(f"# QA {tech}\n", encoding="utf-8")
            (wd / "evidence").mkdir(exist_ok=True)
            (wd / "evidence" / "run.log").write_text("ok\n", encoding="utf-8")
            (wd / "probe" / "src" / "exclude.sh").write_text("echo exclude\n", encoding="utf-8")
        elif phase == "calibrate":
            util.write_json(wd / "calibration.json", {
                "schema_version": "1.0",
                "adjustments": [{"technology": "beta", "category": "robustness", "delta": 1.0,
                                 "reason": "QA for beta was harsher"},
                                {"technology": "beta", "category": "token_cost", "delta": 1.0,
                                 "reason": "invalid: objective-only"}],
                "harness_exclusions": [], "commentary": "Consistent overall.",
            })
        return {"name": phase, "session_id": resume or session_id, "model": model, "subtype": "success",
                "is_error": False, "exit_code": 0, "timed_out": False, "wall_clock_s": 1.0,
                "num_turns": 3, "total_cost_usd": 0.01, "usage": {}, "tool_calls": {},
                "tool_results": 0, "tool_errors": 0, "result_text": "done"}

    def phases(self, tech=None):
        return [c["phase"] for c in self.calls if tech is None or c["tech"] == tech]


class QATestBase(unittest.TestCase):
    mode = "local"
    techs = ("alpha", "beta")

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-qa-"))
        prompts = self.tmp / "prompts"
        for name, text in TEMPLATES.items():
            (prompts / "qa").mkdir(parents=True, exist_ok=True)
            (prompts / "qa" / name).write_text(text, encoding="utf-8")
        rubric_dir = self.tmp / "rubric"
        rubric_dir.mkdir()
        (rubric_dir / "RUBRIC.md").write_text("# anchors\n", encoding="utf-8")
        (rubric_dir / "scorecard.schema.json").write_text("{}\n", encoding="utf-8")
        self.prompts = prompts
        self.sandboxes: list[LocalSandbox] = []
        self.patches = [
            mock.patch.object(config, "PROMPTS_DIR", prompts),
            mock.patch.object(config, "RUBRIC_DIR", rubric_dir),
            mock.patch.object(config, "HARNESS_LIB", write_lib(self.tmp / "lib")),
            mock.patch.object(qa, "open_sandbox", self._open_sandbox),
            mock.patch.object(qa, "sandbox_notes", lambda mode: f"SANDBOX-NOTES-{mode}"),
            mock.patch.object(qa, "resolve_technology",
                              lambda t: SimpleNamespace(id=t, label=t.upper(), setup=f"echo setup {t}",
                                                        hints="", check="", has_profile=True)),
            mock.patch.object(util, "log", lambda *a, **k: None),
        ]
        for p in self.patches:
            p.start()
        self.cfg, self.layout = self.make_run()
        rubric = scoring.load_rubric(self.cfg)
        self.qa_ids = [c["id"] for c in scoring.qa_categories(rubric)]

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _open_sandbox(self, cfg, *, name, workdir, log_path, tech_setup=""):
        sb = LocalSandbox(workdir, mode=self.mode, name=name, tech_setup=tech_setup, log_path=log_path)
        self.sandboxes.append(sb)
        return sb

    def make_run(self, *, spec_harness: bool = False):
        cfg = load_config(overrides=[
            f'paths.runs_dir="{self.tmp / "runs"}"', f'paths.local_workdir_root="{self.tmp / "work"}"',
            f'sandbox.mode="{self.mode}"', 'qa.model="sonnet"', "qa.max_parallel=2",
            "qa.repair_attempts=2", "harness.build_timeout_minutes=1",
        ])
        layout = RunLayout(cfg, "qarun")
        spec = layout.spec_dir
        spec.mkdir(parents=True)
        (spec / "SPEC.md").write_text(SPEC_MD, encoding="utf-8")
        (spec / "qa_notes.md").write_text(QA_NOTES, encoding="utf-8")
        (spec / "assets").mkdir()
        (spec / "assets" / "sample.txt").write_text("a b c\n", encoding="utf-8")
        if spec_harness:
            write_harness(spec / "harness")
        util.write_json(layout.run_json, {
            "schema_version": "1.0", "run_id": "qarun", "created_at": util.now_iso(),
            "spec": {"name": "toy", "source": str(spec), "requirements": [
                {"id": "FR-1", "priority": "MUST", "text": "Counts words."},
                {"id": "FR-2", "priority": "SHOULD", "text": "Prints them."}]},
            "technologies": [{"id": t, "label": t.upper(), "has_profile": True} for t in self.techs],
            "build": {"model": "opus", "sandbox": self.mode, "status": {t: "succeeded" for t in self.techs}},
        })
        for i, tech in enumerate(self.techs):
            ws = write_subject(self.tmp / "workspaces" / tech)
            util.write_json(layout.build_json(tech), {
                "schema_version": "1.0", "technology": tech, "status": "succeeded",
                "delivery_valid": True, "delivery_problems": [], "workspace": str(ws),
                "totals": {"total_cost_usd": 1.0 + i, "wall_clock_s": 100.0 * (i + 1), "num_turns": 10 + i,
                           "tool_results": 20, "tool_errors": i},
            })
        return cfg, layout

    def fake(self, **kw) -> FakeClaude:
        f = FakeClaude(self.qa_ids, ["FR-1", "FR-2"], **kw)
        p = mock.patch.object(qa, "run_claude", f)
        p.start()
        self.addCleanup(p.stop)
        return f


class LocalModeTest(QATestBase):
    def test_full_flow_with_repair(self) -> None:
        fake = self.fake(invalid_first={"beta"})
        layout = self.layout
        result = qa.run_qa(self.cfg, layout)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcomes"], {"plan": "succeeded", "alpha": "succeeded",
                                              "beta": "succeeded", "calibration": "succeeded"})
        self.assertTrue(Path(result["report"]).is_file())
        self.assertEqual(fake.phases("alpha"), ["evaluate"])
        self.assertEqual(fake.phases("beta"), ["evaluate", "evaluate"])     # evaluate + 1 repair
        self.assertEqual(fake.phases(None).count("plan"), 1)
        self.assertEqual(fake.phases(None).count("calibrate"), 1)
        for c in fake.calls:
            self.assertEqual((c["role"], c["plugin"], c["model"]), ("qa", "qa-toolkit", "sonnet"))
            self.assertEqual(util.unresolved_placeholders(c["prompt"]), [], c["phase"])
            self.assertEqual(util.unresolved_placeholders(c["claude_md"]), [], c["phase"])

        # repair resumed the same session with the validation errors
        ev, rep = [c for c in fake.calls if c["tech"] == "beta"]
        self.assertIsNotNone(ev["session_id"])
        self.assertIsNone(ev["resume"])
        self.assertEqual(rep["resume"], ev["session_id"])
        self.assertIn("missing categories", rep["prompt"])
        self.assertTrue(rep["prompt"].startswith("Your scorecard.json for beta is invalid:\n- "))
        self.assertEqual(rep["transcript"], ev["transcript"])           # one transcript per session
        self.assertEqual([s["name"] for s in util.read_json(layout.qa_tech_out("beta") / "session.json")],
                         ["evaluate", "repair-1"])

        # limits come from qa.<phase>.*
        self.assertEqual(ev["max_turns"], self.cfg["qa"]["evaluate"]["max_turns"])
        self.assertEqual(ev["timeout_s"], self.cfg["qa"]["evaluate"]["timeout_minutes"] * 60)

        # plan: separate work dir outside the run dir, never sees an implementation
        plan_call = next(c for c in fake.calls if c["phase"] == "plan")
        plan_work = layout.qa_plan_work("local")
        self.assertEqual(plan_call["workdir"], plan_work)
        self.assertNotEqual(plan_work, layout.qa_plan_out())
        self.assertIn("Plan run qarun (toy). SANDBOX-NOTES-local qa_notes=yes", plan_call["claude_md"])
        for name in ("SPEC.md", "qa_notes.md", "spec_assets/sample.txt", "harness/harness_lib/__init__.py"):
            self.assertTrue((plan_work / name).exists(), name)
        self.assertEqual(list(plan_work.rglob("delivery.json")), [])
        # plan outputs copied back, harness_lib refreshed
        out = layout.qa_plan_out()
        for name in ("TEST_PLAN.md", "CHANGE_REQUEST.md", "harness/run_acceptance.sh", "session.json"):
            self.assertTrue((out / name).exists(), name)
        self.assertIn("current", (out / "harness" / "harness_lib" / "__init__.py").read_text())

        # evaluate: seeded work dir per §7.3
        for tech in self.techs:
            work = layout.qa_tech_work(tech, "local")
            for name in ("CLAUDE.md", "SPEC.md", "qa_notes.md", "spec_assets/sample.txt", "TEST_PLAN.md",
                         "CHANGE_REQUEST.md", "build_metrics.json", "rubric/RUBRIC.md",
                         "rubric/scorecard.schema.json", "subject/scripts/run.sh", "probe/.git",
                         "harness/run_acceptance.sh"):
                self.assertTrue((work / name).exists(), f"{tech}: {name}")
            md = (work / "CLAUDE.md").read_text()
            self.assertIn(f"QA of {tech} ({tech.upper()}) in qarun", md)
            self.assertIn("- `robustness` — **", md)
            self.assertIn("Requirements: FR-1, FR-2", md)
            self.assertIn("shared acceptance suite: 2/3 passed", md)
            # outputs copied to the run dir
            o = layout.qa_tech_out(tech)
            for name in ("scorecard.json", "QA_REPORT.md", "evidence/run.log", "harness_results/summary.json",
                         "harness_results/acceptance.json", "probe_diff.json", "session.json",
                         "transcript.jsonl"):
                self.assertTrue((o / name).exists(), f"{tech}: {name}")
            diff = util.read_json(o / "probe_diff.json")
            self.assertEqual(diff["files"], ["src/exclude.sh"])
            self.assertFalse((o / "subject").exists())          # big dirs stay in the work dir

        # one sandbox per job with the right name and tech setup
        names = {sb.name: sb.kw.get("tech_setup") for sb in self.sandboxes}
        self.assertEqual(names, {"abench-qarun-qa-plan": "", "abench-qarun-qa-alpha": "echo setup alpha",
                                 "abench-qarun-qa-beta": "echo setup beta",
                                 "abench-qarun-qa-calibration": ""})

        # calibration work dir seeded per §7.4
        cal_call = next(c for c in fake.calls if c["phase"] == "calibrate")
        cw = cal_call["workdir"]
        for name in ("scorecards/alpha.json", "scorecards/beta.json", "qa_reports/beta.md",
                     "harness_results/alpha/acceptance.json", "harness_results/beta/summary.json",
                     "scores.preliminary.json", "SPEC.md", "RUBRIC.md"):
            self.assertTrue((cw / name).exists(), name)
        self.assertIn("Calibrate qarun: alpha, beta", cal_call["prompt"])
        self.assertIn("max delta 2", cal_call["prompt"])
        self.assertTrue(layout.calibration_json().exists())
        self.assertTrue(layout.scores_preliminary_json.exists())

        scores = util.read_json(layout.scores_json)
        self.assertTrue(scores["calibrated"])
        self.assertEqual(scores["ranking"], ["alpha", "beta"])
        self.assertEqual(scores["technologies"]["beta"]["categories"]["robustness"]["calibration_delta"], 1.0)

        qa_sec = layout.load_run()["qa"]
        self.assertEqual(qa_sec["model"], "sonnet")
        self.assertEqual(qa_sec["sandbox"], "local")
        self.assertEqual(qa_sec["work_root"], str(layout.work_root("local")))
        self.assertEqual(qa_sec["status"], {"plan": "succeeded", "alpha": "succeeded", "beta": "succeeded",
                                            "calibration": "succeeded"})

        # second invocation: everything is done → nothing runs again
        n = len(fake.calls)
        again = qa.run_qa(self.cfg, layout)
        self.assertTrue(again["ok"], again)
        self.assertEqual(len(fake.calls), n)
        self.assertEqual(set(again["outcomes"].values()), {"skipped"})
        self.assertEqual(again["status"]["beta"], "succeeded")

        # --force redoes one technology
        forced = qa.run_qa(self.cfg, layout, techs=["alpha"], phase="evaluate", force=True)
        self.assertTrue(forced["ok"], forced)
        self.assertEqual(fake.phases("alpha"), ["evaluate", "evaluate"])
        self.assertEqual(len(fake.calls), n + 1)
        # ...which makes the calibration stale: it is redone without --force
        import os
        cal = layout.calibration_json()
        os.utime(cal, (cal.stat().st_atime, layout.scorecard("alpha").stat().st_mtime - 10))
        recal = qa.run_qa(self.cfg, layout, phase="calibrate")
        self.assertTrue(recal["ok"], recal)
        self.assertEqual(recal["outcomes"]["calibration"], "succeeded")
        self.assertEqual(fake.phases(None).count("calibrate"), 2)

    def test_repair_attempts_exhausted(self) -> None:
        fake = self.fake(always_invalid={"beta"})
        result = qa.run_qa(self.cfg, self.layout)
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcomes"]["beta"], "failed")
        self.assertEqual(result["outcomes"]["alpha"], "succeeded")
        self.assertEqual(result["outcomes"]["calibration"], "skipped")        # only 1 valid scorecard
        self.assertEqual(fake.phases("beta"), ["evaluate"] * 3)              # 1 + repair_attempts
        out = self.layout.qa_tech_out("beta")
        self.assertTrue((out / "scorecard.json").exists())        # kept; scoring uses its valid parts
        self.assertEqual(len(util.read_json(out / "session.json")), 3)
        self.assertTrue(any("beta: no valid scorecard.json" in e for e in result["errors"]))
        # scoring and the report still happen
        self.assertTrue(Path(result["report"]).is_file())
        scores = util.read_json(self.layout.scores_json)
        self.assertIn("beta", scores["technologies"])
        self.assertIn("beta: scorecard.json has 1 validation error(s)", "\n".join(scores["warnings"]))
        self.assertIsNotNone(scores["technologies"]["beta"]["categories"]["robustness"]["qa"])

    def test_missing_template_fails_step_clearly(self) -> None:
        (self.prompts / "qa" / "evaluate.md").unlink()
        fake = self.fake()
        result = qa.run_qa(self.cfg, self.layout)
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcomes"]["plan"], "succeeded")
        self.assertEqual((result["outcomes"]["alpha"], result["outcomes"]["beta"]), ("failed", "failed"))
        self.assertTrue(any("prompt template missing" in e and "evaluate.md" in e for e in result["errors"]))
        self.assertEqual(fake.phases("alpha"), [])

    def test_evaluate_without_plan_fails(self) -> None:
        fake = self.fake()
        result = qa.run_qa(self.cfg, self.layout, phase="evaluate")
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcomes"], {"alpha": "failed", "beta": "failed"})
        self.assertTrue(any("no shared harness" in e for e in result["errors"]))
        self.assertEqual(fake.calls, [])

    def test_unknown_technology_reported(self) -> None:
        self.fake()
        result = qa.run_qa(self.cfg, self.layout, techs=["zig"], phase="plan")
        self.assertEqual(result["outcomes"]["zig"], "failed")
        self.assertFalse(result["ok"])

    def test_bad_phase(self) -> None:
        with self.assertRaises(ValueError):
            qa.run_qa(self.cfg, self.layout, phase="nope")


class DockerModeSpecHarnessTest(QATestBase):
    mode = "docker"

    def setUp(self) -> None:
        super().setUp()
        shutil.rmtree(self.tmp / "runs")
        self.cfg, self.layout = self.make_run(spec_harness=True)

    def test_spec_harness_skips_plan_and_harness_phase_only(self) -> None:
        fake = self.fake()
        result = qa.run_qa(self.cfg, self.layout, phase="harness")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcomes"], {"plan": "skipped", "alpha": "succeeded", "beta": "succeeded"})
        self.assertEqual(fake.calls, [])                      # no LLM at all
        plan = self.layout.qa_plan_out()
        self.assertIn("current", (plan / "harness" / "harness_lib" / "__init__.py").read_text())
        self.assertIn("--exclude FILE", (plan / "CHANGE_REQUEST.md").read_text())
        self.assertNotIn("## Other", (plan / "CHANGE_REQUEST.md").read_text())
        self.assertTrue((plan / "TEST_PLAN.md").exists())
        for tech in self.techs:
            # docker mode: work dir == out dir
            self.assertEqual(self.layout.qa_tech_work(tech, "docker"), self.layout.qa_tech_out(tech))
            summary = util.read_json(self.layout.harness_results(tech) / "summary.json")
            self.assertEqual(summary["acceptance"]["passed"], 2)
            self.assertFalse(self.layout.scorecard(tech).exists())
        self.assertIsNone(result["report"])

    def test_all_phases_with_spec_harness(self) -> None:
        fake = self.fake()
        result = qa.run_qa(self.cfg, self.layout)
        self.assertTrue(result["ok"], result)
        self.assertNotIn("plan", fake.phases())
        self.assertEqual(self.layout.load_run()["qa"]["status"]["plan"], "skipped")
        for tech in self.techs:
            self.assertTrue(self.layout.scorecard(tech).exists())
            self.assertTrue((self.layout.qa_tech_out(tech) / "CHANGE_REQUEST.md").exists())
        self.assertTrue((self.layout.report_dir / "report.md").exists())

    def test_regenerate_harness_runs_plan(self) -> None:
        fake = self.fake()
        result = qa.run_qa(self.cfg, self.layout, phase="plan", regenerate_harness=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(fake.phases(), ["plan"])
        self.assertEqual(fake.calls[0]["workdir"], self.layout.qa_plan_out())   # docker: work == out
        self.assertEqual(result["outcomes"], {"plan": "succeeded"})


class HelpersTest(unittest.TestCase):
    def test_extract_change_request(self) -> None:
        self.assertEqual(qa.extract_change_request(QA_NOTES), "Add an `--exclude FILE` option.")
        self.assertIsNone(qa.extract_change_request("# notes\n\nnothing here\n"))

    def test_real_templates_use_known_placeholders(self) -> None:
        """Whatever prompts/qa templates exist must render with the mapping qa.py supplies."""
        qa_dir = config.PROMPTS_DIR / "qa"
        found = 0
        for name, keys in qa.TEMPLATE_PLACEHOLDERS.items():
            path = qa_dir / name
            if not path.is_file():
                continue
            found += 1
            text = util.render_file(path, {k: "x" for k in keys})
            with self.subTest(template=name):
                self.assertEqual(util.unresolved_placeholders(text), [])
        if not found:
            self.skipTest("no prompts/qa templates yet")


if __name__ == "__main__":
    unittest.main()
