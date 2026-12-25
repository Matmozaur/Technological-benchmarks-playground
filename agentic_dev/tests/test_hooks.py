"""The benchmark subagents' hooks: bench_guard.py (information barriers) and
bench_delivery_gate.py (builder stop gate)."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
HOOKS = REPO / ".claude" / "hooks"
FIXTURES = HERE / "fixtures" / "subjects"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, HOOKS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = _load("bench_guard")
gate = _load("bench_delivery_gate")


class GuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="abench-guard-")).resolve()
        (self.repo / "agentic_dev" / "work").mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.repo)})
        self.env.start()
        self.runs = "agentic_dev/work/r1"

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.repo, ignore_errors=True)

    def call(self, role, tool, agent="a1", **ti):
        return guard.decide(role, {"tool_name": tool, "tool_input": ti, "agent_id": agent,
                                   "cwd": str(self.repo)})

    def p(self, rel: str) -> str:
        return str(self.repo / rel)

    def test_builder_claims_its_workspace_and_is_kept_there(self) -> None:
        ws = f"{self.runs}/builds/go/workspace"
        self.assertIsNone(self.call("builder", "Read", file_path=self.p(f"{self.runs}/builds/go/BRIEF.md")))
        self.assertIsNone(self.call("builder", "Write", file_path=self.p(f"{ws}/main.go")))
        self.assertIsNone(self.call("builder", "Bash", command=f"cd {self.p(ws)} && go test ./..."))
        self.assertIsNone(self.call("builder", "Read", file_path="/usr/include/stdio.h"))
        self.assertIsNone(self.call("builder", "Read",
                                    file_path=self.p(".claude/skills/bench-builder-delivery-contract/SKILL.md")))
        for tool, ti in (
            ("Read", {"file_path": self.p(f"{self.runs}/builds/rust/workspace/src/main.rs")}),
            ("Bash", {"command": f"ls {self.p(self.runs)}/builds/python"}),
            ("Read", {"file_path": self.p(f"{self.runs}/qa/go/scorecard.json")}),
            ("Read", {"file_path": self.p(f"{self.runs}/spec/qa_notes.md")}),
            ("Read", {"file_path": self.p("agentic_dev/runs/r1/builds/go/build.json")}),
            ("Bash", {"command": "cat agentic_dev/runs/r1/scores.json"}),
            ("Bash", {"command": "cat ../../spec/qa_notes.md"}),
            ("Read", {"file_path": self.p("agentic_dev/specs/smoke-wordfreq/SPEC.md")}),
            ("Read", {"file_path": self.p("agentic_dev/work/r2/builds/go/workspace/x")}),
            ("Write", {"file_path": self.p(".claude/skills/x/SKILL.md")}),
            ("Glob", {"pattern": "**/*.go"}),
        ):
            self.assertIsNotNone(self.call("builder", tool, **ti), (tool, ti))

    def test_parallel_builders_have_separate_claims(self) -> None:
        self.assertIsNone(self.call("builder", "Write", agent="A", file_path=self.p(f"{self.runs}/builds/go/workspace/a")))
        self.assertIsNone(self.call("builder", "Write", agent="B", file_path=self.p(f"{self.runs}/builds/rust/workspace/a")))
        self.assertIsNotNone(self.call("builder", "Read", agent="A", file_path=self.p(f"{self.runs}/builds/rust/workspace/a")))
        self.assertIsNotNone(self.call("builder", "Read", agent="B", file_path=self.p(f"{self.runs}/builds/go/workspace/a")))

    def test_planner_never_sees_builds(self) -> None:
        self.assertIsNone(self.call("qa-plan", "Write", file_path=self.p(f"{self.runs}/qa/plan/harness/tests/t.py")))
        self.assertIsNone(self.call("qa-plan", "Read", file_path=self.p("agentic_dev/harness_lib/runner.py")))
        self.assertIsNotNone(self.call("qa-plan", "Read", file_path=self.p(f"{self.runs}/builds/go/workspace/x")))
        self.assertIsNotNone(self.call("qa-plan", "Bash", command=f"ls {self.p(self.runs)}/qa/go"))

    def test_evaluator_scoped_to_one_technology(self) -> None:
        self.assertIsNone(self.call("qa-tech", "Read", file_path=self.p(f"{self.runs}/qa/go/BRIEF.md")))
        self.assertIsNone(self.call("qa-tech", "Bash", command=f"cd {self.p(self.runs)}/qa/go && bash subject/scripts/run.sh"))
        self.assertIsNotNone(self.call("qa-tech", "Read", file_path=self.p(f"{self.runs}/qa/rust/scorecard.json")))
        self.assertIsNotNone(self.call("qa-tech", "Write", file_path=self.p(f"{self.runs}/qa/plan/harness/x")))

    def test_calibrator_writes_only_calibration(self) -> None:
        self.assertIsNone(self.call("qa-calibrate", "Read", file_path=self.p(f"{self.runs}/qa/calibration/scorecards/go.json")))
        self.assertIsNone(self.call("qa-calibrate", "Write", file_path=self.p(f"{self.runs}/qa/calibration/calibration.json")))
        self.assertIsNotNone(self.call("qa-calibrate", "Write", file_path=self.p(f"{self.runs}/qa/go/scorecard.json")))
        self.assertIsNotNone(self.call("qa-calibrate", "Read", file_path=self.p(f"{self.runs}/qa/go/scorecard.json")))
        self.assertIsNotNone(self.call("qa-calibrate", "Read", file_path=self.p(f"{self.runs}/builds/go/workspace/x")))

    def test_cli_exit_codes(self) -> None:
        def run(role, event):
            return subprocess.run([sys.executable, str(HOOKS / "bench_guard.py"), role], input=json.dumps(event),
                                  capture_output=True, text=True, env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.repo)})
        bad = run("builder", {"tool_name": "Read", "tool_input": {"file_path": self.p(f"{self.runs}/spec/qa_notes.md")}})
        self.assertEqual(bad.returncode, 2)
        self.assertIn("bench_guard", bad.stderr)
        self.assertEqual(run("builder", {"tool_name": "Read", "tool_input": {"file_path": "/tmp/x"}}).returncode, 0)
        self.assertEqual(run("unknown-role", {"tool_name": "Read"}).returncode, 0)
        garbage = subprocess.run([sys.executable, str(HOOKS / "bench_guard.py"), "builder"], input="{not json",
                                 capture_output=True, text=True)
        self.assertEqual(garbage.returncode, 0)


class DeliveryGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="abench-gate-")).resolve()
        self.ws = self.repo / "agentic_dev" / "work" / "r1" / "builds" / "python" / "workspace"
        self.ws.mkdir(parents=True)
        gate.REPO = self.repo

    def tearDown(self) -> None:
        gate.REPO = REPO
        shutil.rmtree(self.repo, ignore_errors=True)

    def test_blocks_until_contract_met_via_claim(self) -> None:
        claims = self.repo / "agentic_dev" / "work" / ".guard"
        claims.mkdir(parents=True)
        (claims / "agent-1.json").write_text(json.dumps({"role": "builder", "run": "r1", "tech": "python"}))
        event = {"agent_id": "agent-1"}
        d = gate.decide(event, env={})
        self.assertEqual(d["decision"], "block")
        self.assertIn("delivery.json", d["reason"])
        shutil.copytree(FIXTURES / "wordfreq_ref", self.ws, dirs_exist_ok=True)
        self.assertIsNone(gate.decide(event, env={}))
        self.assertIsNone(gate.decide(event, env={"AGENTIC_BENCH_ENFORCE_DELIVERY": "0"}))

    def test_workspace_from_transcript_and_block_limit(self) -> None:
        tr = self.repo / "t.jsonl"
        tr.write_text(json.dumps({"message": f"WORKSPACE: {self.ws}\nBRIEF: x"}) + "\n")
        event = {"agent_transcript_path": str(tr)}
        self.assertEqual(gate.find_workspace(event), self.ws)
        blocks = [gate.decide(event, env={}) for _ in range(5)]
        self.assertEqual(sum(1 for b in blocks if b), 3)


if __name__ == "__main__":
    unittest.main()
