"""harness.py: clean rebuild + shared suites for one technology."""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from agentic_bench import config as _config
from agentic_bench import harness, util
from agentic_bench.config import load_config
from agentic_bench.layout import RunLayout

ACCEPTANCE = """#!/usr/bin/env bash
mkdir -p "$2"; echo '{"total": 3, "passed": 2, "failed": 1, "errored": 0, "skipped": 0, "tests": []}' > "$2/acceptance.json"
"""
PERF = """#!/usr/bin/env bash
mkdir -p "$2"; echo '{"metrics": [{"name": "wall_s", "value": 1.5, "better": "lower", "kind": "performance"}]}' > "$2/perf.json"
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class HarnessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-harness-"))
        self.cfg = load_config(overrides=[f'paths.runs_dir="{self.tmp / "runs"}"', f'paths.work_dir="{self.tmp / "work"}"',
                                          "harness.build_timeout_minutes=0.02"])
        self.layout = RunLayout(self.cfg, "r1")
        self.src = self.tmp / "spec_harness"
        write(self.src / "run_acceptance.sh", ACCEPTANCE)
        write(self.src / "run_perf.sh", PERF)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def subject(self, tech: str, build: str = "exit 0") -> Path:
        ws = self.layout.workspace(tech)
        write(ws / "scripts" / "build.sh", f"#!/usr/bin/env bash\necho building\n{build}\n")
        write(ws / "scripts" / "test.sh", "#!/usr/bin/env bash\nexit 0\n")
        write(ws / "scripts" / "run.sh", "#!/usr/bin/env bash\nexit 0\n")
        write(ws / "node_modules" / "junk.js", "x")
        write(ws / "CLAUDE.md", "builder notes")
        return ws

    def test_clean_copy_leaves_out_ignored_files(self) -> None:
        ws = self.subject("php", build="test ! -e vendor/dep.php && test -e third_party/lib/lib.c && test -e new.php")
        write(ws / ".gitignore", "/vendor/\n")
        write(ws / "vendor" / "dep.php", "x")
        write(ws / "third_party" / "lib" / "lib.c", "int x;")
        util.git(ws / "third_party" / "lib", "init", "-q")     # a cloned dependency with its own .git
        util.git_init_baseline(ws)
        write(ws / "new.php", "x")                             # not committed, but not ignored either
        s = harness.run_harness(self.cfg, self.layout, "php", self.src)
        self.assertEqual(s["build"]["exit_code"], 0)
        self.assertEqual(len(s["harness_sha256"]), 64)
        # the builder's own checker has to copy the same files
        checker = _config.REPO_ROOT / ".claude/skills/bench-builder-delivery/scripts/check_delivery.py"
        spec = importlib.util.spec_from_file_location("check_delivery", checker)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        files = lambda d: {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()}  # noqa: E731
        util.copy_subject(ws, self.tmp / "a")
        mod.copy(ws, self.tmp / "b")
        self.assertEqual(files(self.tmp / "a") - {"CLAUDE.builder.md"}, files(self.tmp / "b") - {"CLAUDE.md"})

    def test_success(self) -> None:
        self.subject("go")
        s = harness.run_harness(self.cfg, self.layout, "go", self.src)
        self.assertEqual(s["build"]["exit_code"], 0)
        self.assertEqual((s["acceptance"]["passed"], s["acceptance"]["total"]), (2, 3))
        self.assertEqual(s["perf"]["metrics"], 1)
        qa = self.layout.qa_work("go")
        self.assertFalse((qa / "subject" / "node_modules").exists())          # clean copy
        self.assertTrue((qa / "subject" / "CLAUDE.builder.md").is_file())     # builder notes don't load into QA
        self.assertTrue((qa / "harness" / "harness_lib" / "__init__.py").is_file())
        out = self.layout.harness_results("go")
        self.assertEqual(util.read_json(out / "summary.json")["acceptance"]["passed"], 2)
        self.assertIn("building", (out / "build.log").read_text())
        self.assertIn("2/3 passed", harness.summary_text(s))

    def test_program_size_after_build_before_tests(self) -> None:
        ws = self.subject("go", build="mkdir -p bin && head -c 5000 /dev/zero > bin/app")
        write(ws / "scripts" / "test.sh", "#!/usr/bin/env bash\nhead -c 2000000 /dev/zero > test_cache.bin\n")
        s = harness.run_harness(self.cfg, self.layout, "go", self.src)
        size = s["program_size"]
        self.assertGreaterEqual(size["bytes"], 5000)
        self.assertLess(size["bytes"], 100_000)          # the test.sh output is not counted
        self.assertIn(".git", size["excluded"])
        self.subject("go", build="exit 3")
        self.assertNotIn("program_size", harness.run_harness(self.cfg, self.layout, "go", self.src))

    def test_program_size_rules(self) -> None:
        root = self.tmp / "delivery"
        write(root / "src" / "main.rs", "x" * 100)
        write(root / "target" / "release" / "app", "y" * 1000)
        write(root / "target" / "release" / "build" / "dep.rlib", "z" * 50_000)
        write(root / "sub" / "obj" / "tmp.o", "z" * 50_000)
        write(root / ".git" / "objects" / "pack", "z" * 50_000)
        write(root / "SPEC.md", "z" * 50_000)
        (root / "target" / "release" / "app-hardlink").hardlink_to(root / "target" / "release" / "app")
        (root / "link").symlink_to(root / "target" / "release" / "build" / "dep.rlib")
        size = util.program_size(root, ["target/*/build", "**/obj"])
        self.assertEqual((size["bytes"], size["files"]), (1100, 2))
        self.assertEqual(size["mb"], 0.0)
        self.assertEqual(util.program_size(root)["bytes"], 1100 + 100_000)

    def test_failed_build_skips_suites(self) -> None:
        self.subject("go", build="exit 3")
        s = harness.run_harness(self.cfg, self.layout, "go", self.src)
        self.assertEqual(s["build"]["exit_code"], 3)
        self.assertFalse(s["acceptance"]["ran"])
        self.assertEqual(s["acceptance"]["total"], 0)
        self.assertIn("FAILED (exit 3)", harness.summary_text(s))

    def test_build_timeout_kills_process_group(self) -> None:
        self.subject("go", build="sleep 30 & wait")
        s = harness.run_harness(self.cfg, self.layout, "go", self.src)
        self.assertTrue(s["build"]["timed_out"])
        self.assertLess(s["build"]["duration_s"], 10)
        self.assertFalse(s["perf"]["ran"])

    def test_no_workspace(self) -> None:
        s = harness.run_harness(self.cfg, self.layout, "rust", self.src)
        self.assertEqual(s["build"]["reason"], "no workspace")
        self.assertTrue((self.layout.harness_results("rust") / "summary.json").is_file())


if __name__ == "__main__":
    unittest.main()
