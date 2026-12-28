"""bench_guard.py: the information barriers of the benchmark subagents."""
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

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("bench_guard", REPO / ".claude" / "hooks" / "bench_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class GuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="abench-guard-")).resolve()
        (self.repo / "agentic_dev" / "work").mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.repo)})
        self.env.start()
        self.w = "agentic_dev/work/r1"

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.repo, ignore_errors=True)

    def call(self, role, tool, agent="a1", **ti):
        return guard.decide(role, {"tool_name": tool, "tool_input": ti, "agent_id": agent, "cwd": str(self.repo)})

    def p(self, rel: str) -> str:
        return str(self.repo / rel)

    def test_builder_is_kept_in_its_workspace(self) -> None:
        ws = f"{self.w}/builds/go/workspace"
        self.assertIsNone(self.call("builder", "Write", file_path=self.p(f"{ws}/main.go")))  # claims go
        self.assertIsNone(self.call("builder", "Bash", command=f"cd {self.p(ws)} && go test ./..."))
        self.assertIsNone(self.call("builder", "Read", file_path=self.p(".claude/skills/bench-builder-delivery/SKILL.md")))
        denied = [
            ("Read", {"file_path": self.p(f"{self.w}/builds/rust/workspace/src/main.rs")}),
            ("Read", {"file_path": self.p(f"{self.w}/qa/go/scorecard.json")}),
            ("Read", {"file_path": self.p("agentic_dev/specs/log-analyzer/harness/tests/_common.py")}),
            ("Read", {"file_path": self.p("agentic_dev/rubric/RUBRIC.md")}),
            ("Read", {"file_path": self.p("agentic_dev/runs/r1/builds/go/build.json")}),
            ("Bash", {"command": "cat agentic_dev/runs/r1/results.json"}),
            ("Bash", {"command": "cat ../../../../website/published/r1/results.json"}),
            ("Bash", {"command": "git show HEAD:docs/ARCHITECTURE.md"}),
            ("Bash", {"command": f"ls {self.p(self.w)}/builds/rust"}),
            ("Bash", {"command": "grep -r run_acceptance /"}),
            ("Write", {"file_path": self.p(".claude/skills/x/SKILL.md")}),
            ("Write", {"file_path": self.p("README.md")}),
            ("Grep", {"pattern": "x"}),
        ]
        for tool, ti in denied:
            with self.subTest(tool=tool, ti=ti):
                self.assertIsNotNone(self.call("builder", tool, **ti))

    def test_parallel_builders_have_separate_claims(self) -> None:
        self.assertIsNone(self.call("builder", "Write", agent="a", file_path=self.p(f"{self.w}/builds/go/workspace/x")))
        self.assertIsNone(self.call("builder", "Write", agent="b", file_path=self.p(f"{self.w}/builds/rust/workspace/x")))
        self.assertIsNotNone(self.call("builder", "Read", agent="a", file_path=self.p(f"{self.w}/builds/rust/workspace/x")))
        self.assertIsNotNone(self.call("builder", "Read", agent="b", file_path=self.p(f"{self.w}/builds/go/workspace/x")))

    def test_evaluator_scoped_to_one_technology(self) -> None:
        self.assertIsNone(self.call("qa", "Write", file_path=self.p(f"{self.w}/qa/go/scorecard.json")))
        self.assertIsNone(self.call("qa", "Bash", command=f"bash {self.p(self.w)}/qa/go/subject/scripts/run.sh summary"))
        self.assertIsNotNone(self.call("qa", "Read", file_path=self.p(f"{self.w}/qa/rust/scorecard.json")))
        self.assertIsNotNone(self.call("qa", "Read", file_path=self.p(f"{self.w}/builds/go/workspace/main.go")))
        self.assertIsNotNone(self.call("qa", "Bash", command="cat agentic_dev/runs/r1/qa/rust/scorecard.json"))

    def test_relative_paths_in_bash(self) -> None:
        for d in ("builds/go/workspace/src", "builds/rust/workspace", "qa/go/subject"):
            (self.repo / self.w / d).mkdir(parents=True)
        for f in ("agentic_dev/config.toml", "agentic_dev/technologies/go.toml", "README.md"):
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / f).write_text("x")
        ws = self.p(f"{self.w}/builds/go/workspace")
        (Path(ws) / ".git").mkdir()
        self.assertIsNone(self.call("builder", "Write", file_path=f"{ws}/main.go"))
        up = "../" * 6
        allowed = [
            f"cd {ws} && go build -o bin/app ./src && ./bin/app < in.txt > out.txt 2>&1",
            f'W="{ws}"; cd "$W/src" && ls .. ../src && git log --oneline | head -3',
            f"cd {ws}\n# don't stop here\ngo vet ./...",
            f"cd {ws} && cat > src/x.sh <<'EOF'\ncd ../../..\ncat ../../rust/workspace/a\nEOF\nbash src/x.sh",
            'T=$(mktemp -d) && cd "$T" && cp -r /tmp/x/* . && cat ../y && git init -q && git add -A',
            f'cd {ws} && python3 -I /tmp/load.py "$PWD" && ls ${{PWD}}/src',
            "curl -s http://localhost:8080/README.md | jq .", "sed -n 's/a/b/p' /etc/hosts", "echo done",
            f"cd {ws} && (cd src && ls ..) && cat ./README.md",
        ]
        denied = [
            f"cd {ws} && ls ../..", f"cd {ws} && cat ../../rust/workspace/main.rs", f"cd {ws}/.. && ls ../rust",
            f"cd {ws} && cat {up}agentic_dev/config.toml", f"cd {ws} && ls {up}*", f"cd {ws} && cc -I../../rust/workspace x.c",
            f"cd {ws} && python3 -c \"print(open('../../rust/workspace/x').read())\"",
            "cat README.md", "cd agentic_dev && cat technologies/go.toml", "cd agentic_dev/technologies; ls", "git log -p",
            f"W={ws}; cat $W/../../rust/workspace/x", f"cat {self.p('agentic_dev/config.toml')}", "echo x > notes.txt",
        ]
        for c in allowed:
            with self.subTest(allowed=c):
                self.assertIsNone(self.call("builder", "Bash", command=c))
        for c in denied:
            with self.subTest(denied=c):
                self.assertIsNotNone(self.call("builder", "Bash", command=c))
        subject = self.p(f"{self.w}/qa/go/subject")      # a copy without .git: git would find the benchmark's
        self.assertIsNotNone(self.call("qa", "Bash", agent="q", command=f"cd {subject} && git log"))
        self.assertIsNone(self.call("qa", "Bash", agent="q", command=f"cd {subject} && git diff --no-index a b"))

    def test_other_ways_around_the_barrier(self) -> None:
        home = "/home/u/.claude/projects/p/s"
        denied = [
            ("mcp__bench-results__agentic_rubric", {}), ("ReadMcpResourceTool", {"server": "bench-results", "uri": "x"}),
            ("WebFetch", {"url": "https://raw.githubusercontent.com/Matmozaur/Technological-benchmarks-playground/main/x"}),
            ("Bash", {"command": "git clone https://github.com/matmozaur/technological-benchmarks-playground /tmp/x"}),
            ("Skill", {"skill": "bench-qa-testing"}), ("Skill", {"skill": "bench-results"}),
            ("Skill", {"skill": "bench-full"}),
            ("Read", {"file_path": f"{home}/subagents/agent-1.jsonl"}), ("Bash", {"command": "ls ~/.claude/projects"}),
            ("Read", {"file_path": self.p(".claude/skills/bench-qa-testing/SKILL.md")}),
        ]
        for tool, ti in denied:
            with self.subTest(tool=tool, ti=ti):
                self.assertIsNotNone(self.call("builder", tool, **ti))
        for tool, ti in (("WebFetch", {"url": "https://pkg.go.dev/net/http"}), ("Skill", {"skill": "my-fixtures"}),
                         ("Read", {"file_path": f"{home}/tool-results/b1.txt"}), ("TodoWrite", {"todos": []}),
                         ("Skill", {"skill": "bench-builder-delivery"})):
            with self.subTest(tool=tool, ti=ti):
                self.assertIsNone(self.call("builder", tool, **ti))
        for name in ("bench-builder", "bench-qa-evaluator"):     # the hook must see every tool
            self.assertIn('matcher: "*"', (REPO / ".claude" / "agents" / f"{name}.md").read_text())

    def test_unknown_role_allows(self) -> None:
        self.assertIsNone(self.call("other", "Read", file_path=self.p("agentic_dev/runs/x")))

    def test_cli_exit_codes(self) -> None:
        script = REPO / ".claude" / "hooks" / "bench_guard.py"
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.repo))

        def run(event, role="builder"):
            return subprocess.run([sys.executable, str(script), role], input=json.dumps(event), text=True,
                                  capture_output=True, env=env)
        r = run({"tool_name": "Read", "tool_input": {"file_path": self.p("agentic_dev/rubric/RUBRIC.md")}, "agent_id": "z"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("bench_guard", r.stderr)
        self.assertEqual(run({"tool_name": "Bash", "tool_input": {"command": "ls /tmp"}}).returncode, 0)
        r = subprocess.run([sys.executable, str(script), "builder"], input="not json", text=True, capture_output=True, env=env)
        self.assertEqual(r.returncode, 0)   # internal errors never break a session


if __name__ == "__main__":
    unittest.main()
