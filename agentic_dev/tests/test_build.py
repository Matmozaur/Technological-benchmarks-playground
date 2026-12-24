"""build.py: delivery validation, extension detection, prompts, run creation and
end-to-end LOCAL-mode builds against tests/fake_claude.py."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_bench import build, technologies, util  # noqa: E402
from agentic_bench.config import PROMPTS_DIR, load_config  # noqa: E402
from agentic_bench.layout import RunLayout  # noqa: E402
from agentic_bench.technologies import resolve_technology  # noqa: E402

TESTS = Path(__file__).resolve().parent
FAKE = TESTS / "fake_claude.py"
SMOKE = TESTS.parent / "specs" / "smoke-wordfreq"
BUILDER_TEMPLATES = ("CLAUDE.md.tmpl", "prepare.md", "build.md")


def _cfg(tmp: Path, *extra: str) -> dict:
    return load_config(overrides=[
        f'paths.runs_dir="{tmp / "runs"}"',
        f'paths.local_workdir_root="{tmp / "work"}"',
        'sandbox.mode="local"',
        "sandbox.local_allow_bypass=true",
        f'claude.bin="{FAKE}"',
        "build.max_parallel=2",
        *extra,
    ])


def _quiet(fn, *a, **kw):
    with redirect_stderr(io.StringIO()):
        return fn(*a, **kw)


def _write_delivery(ws: Path, **overrides) -> None:
    (ws / "scripts").mkdir(parents=True, exist_ok=True)
    for s in ("build", "test", "run"):
        (ws / "scripts" / f"{s}.sh").write_text('#!/usr/bin/env bash\ncd "$(dirname "$0")/.."\ntrue\n')
    shutil.copy(SMOKE / "SPEC.md", ws / "SPEC.md")
    rows = "\n".join(f"| {i} | done | x | y |" for i in
                     ("FR-1", "FR-2", "FR-3", "FR-4", "FR-5", "FR-6", "IR-1", "NFR-1", "NFR-2"))
    (ws / "README.md").write_text("# readme\n\n" + "How to build, run and test this. " * 10)
    (ws / "DELIVERY.md").write_text("# delivery\n\n| ID | status |\n|--|--|\n" + rows + "\n" + "x" * 50)
    d = {"schema_version": "1.0", "technology": "t", "kind": "cli", "setup": None,
         "build": "scripts/build.sh", "test": "scripts/test.sh", "run": "scripts/run.sh", "http": None,
         "requirements": {}, "known_limitations": [], "extensions_used": []}
    d.update(overrides)
    (ws / "delivery.json").write_text(json.dumps(d))


class ValidateDeliveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Path(tempfile.mkdtemp(prefix="abench-dlv-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.ws, ignore_errors=True)

    def _both(self) -> list[list[str]]:
        """Problems according to validate_delivery() (toolkit rules when available) and the built-in rules."""
        with redirect_stderr(io.StringIO()):
            return [build.validate_delivery(self.ws), build.validate_delivery_builtin(self.ws)]

    def test_valid(self) -> None:
        _write_delivery(self.ws)
        for problems in self._both():
            self.assertEqual(problems, [])

    def test_missing_everything(self) -> None:
        for problems in self._both():
            text = " ".join(problems)
            self.assertIn("delivery.json", text)
            self.assertIn("README.md", text)
            self.assertIn("DELIVERY.md", text)

    def test_invalid_json(self) -> None:
        _write_delivery(self.ws)
        (self.ws / "delivery.json").write_text("{not json")
        for problems in self._both():
            self.assertTrue(any("not valid JSON" in p for p in problems), problems)

    def test_missing_keys_and_scripts(self) -> None:
        _write_delivery(self.ws, run="scripts/nope.sh")
        d = json.loads((self.ws / "delivery.json").read_text())
        del d["test"]
        (self.ws / "delivery.json").write_text(json.dumps(d))
        for problems in self._both():
            text = " ".join(problems)
            self.assertIn("'test'", text)
            self.assertIn("scripts/nope.sh", text)

    def test_kind_mismatch_and_escape(self) -> None:
        _write_delivery(self.ws, kind="http", setup="../outside.sh")
        for problems in self._both():
            text = " ".join(problems)
            self.assertIn("does not match", text)
            self.assertIn("setup", text)

    def test_builtin_fallback_when_rules_missing(self) -> None:
        _write_delivery(self.ws)
        with mock.patch.object(build, "_rules_module", None), \
                mock.patch.object(build, "DELIVERY_RULES", self.ws / "missing_rules.py"):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(build.validate_delivery(self.ws), [])
                (self.ws / "README.md").unlink()
                self.assertEqual(build.validate_delivery(self.ws), ["README.md is missing"])


class DetectExtensionsTest(unittest.TestCase):
    def test_detect(self) -> None:
        ws = Path(tempfile.mkdtemp(prefix="abench-ext-"))
        try:
            self.assertEqual(build.detect_extensions(ws), {"skills_added": [], "agents_added": [],
                                                           "mcp_servers": [], "plugins_enabled": []})
            (ws / ".claude" / "skills" / "b-skill").mkdir(parents=True)
            (ws / ".claude" / "skills" / "a-skill").mkdir(parents=True)
            (ws / ".claude" / "skills" / "stray.txt").write_text("x")
            (ws / ".claude" / "agents" / "nested").mkdir(parents=True)
            (ws / ".claude" / "agents" / "reviewer.md").write_text("x")
            (ws / ".claude" / "agents" / "nested" / "tester.md").write_text("x")
            util.write_json(ws / ".mcp.json", {"mcpServers": {"docs": {}, "db": {}}})
            util.write_json(ws / ".claude" / "settings.json",
                            {"enableAllProjectMcpServers": True,
                             "enabledPlugins": {"p1@m": True, "off@m": False}})
            util.write_json(ws / ".claude" / "settings.local.json", {"enabledPlugins": {"p2@m": True}})
            self.assertEqual(build.detect_extensions(ws), {
                "skills_added": ["a-skill", "b-skill"], "agents_added": ["reviewer", "tester"],
                "mcp_servers": ["db", "docs"], "plugins_enabled": ["p1@m", "p2@m"]})
            (ws / ".mcp.json").write_text("garbage")
            self.assertEqual(build.detect_extensions(ws)["mcp_servers"], [])
        finally:
            shutil.rmtree(ws, ignore_errors=True)


class PromptTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-prompt-"))
        self.cfg = _cfg(self.tmp)
        self.layout = RunLayout(self.cfg, "r1")
        self.tech = resolve_technology("Zig")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mapping(self) -> None:
        m = build.builder_prompt_mapping(self.cfg, self.layout, self.tech)
        self.assertEqual(set(m), {"TECH_ID", "TECH_LABEL", "TECH_HINTS", "RUN_ID", "SANDBOX_NOTES"})
        self.assertEqual((m["TECH_ID"], m["TECH_LABEL"], m["RUN_ID"]), ("zig", "Zig", "r1"))
        self.assertIn("developer's machine", m["SANDBOX_NOTES"])

    def test_custom_templates_render_fully(self) -> None:
        d = self.tmp / "prompts" / "builder"
        d.mkdir(parents=True)
        for name in BUILDER_TEMPLATES:
            (d / name).write_text("{{TECH_ID}} {{TECH_LABEL}} {{TECH_HINTS}} {{RUN_ID}} {{SANDBOX_NOTES}}")
        m = build.builder_prompt_mapping(self.cfg, self.layout, self.tech)
        with mock.patch.object(build, "PROMPTS_DIR", self.tmp / "prompts"):
            for name in BUILDER_TEMPLATES:
                text = build.render_builder_template(name, m)
                self.assertEqual(util.unresolved_placeholders(text), [])
                self.assertTrue(text.startswith("zig Zig Implement it in Zig. r1 "))

    def test_fallback_templates_render_fully(self) -> None:
        m = build.builder_prompt_mapping(self.cfg, self.layout, self.tech)
        with mock.patch.object(build, "PROMPTS_DIR", self.tmp / "nowhere"):
            for name in BUILDER_TEMPLATES:
                with redirect_stderr(io.StringIO()) as err:
                    text = build.render_builder_template(name, m)
                self.assertIn("missing", err.getvalue())
                self.assertEqual(util.unresolved_placeholders(text), [])
                self.assertIn("Zig", text)

    def test_repo_templates_render_fully(self) -> None:
        """The shipped builder prompts only use the builder placeholder set."""
        missing = [n for n in BUILDER_TEMPLATES if not (PROMPTS_DIR / "builder" / n).is_file()]
        if missing:
            self.skipTest(f"builder templates not written yet: {missing}")
        for mode in ("docker", "local"):
            cfg = load_config(overrides=[f'sandbox.mode="{mode}"'])
            m = build.builder_prompt_mapping(cfg, self.layout, resolve_technology("python"))
            for name in BUILDER_TEMPLATES:
                text = util.render_file(PROMPTS_DIR / "builder" / name, m)
                self.assertEqual(util.unresolved_placeholders(text), [], f"{name} ({mode})")
                self.assertNotIn("qa_notes", text.replace("qa_notes.md", ""), name)


class CreateRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-run-"))
        self.cfg = _cfg(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_create(self) -> None:
        layout = build.create_run(self.cfg, str(SMOKE), ["python", "Python", "Zig 0.13"], run_id="r1")
        data = layout.load_run()
        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(data["run_id"], "r1")
        self.assertEqual(data["spec"]["name"], "smoke-wordfreq")
        self.assertEqual(data["spec"]["source"], str(SMOKE))
        self.assertIn("FR-1", [r["id"] for r in data["spec"]["requirements"]])
        self.assertEqual([t["id"] for t in data["technologies"]], ["python", "zig-0.13"])
        self.assertEqual(data["technologies"][1], {"id": "zig-0.13", "label": "Zig 0.13", "has_profile": False})
        b = data["build"]
        self.assertEqual((b["model"], b["sandbox"]), ("opus", "local"))
        self.assertEqual(b["work_root"], str((self.tmp / "work" / "r1").resolve()))
        self.assertEqual(b["status"], {"python": "pending", "zig-0.13": "pending"})
        self.assertIn("max_parallel", b["config"]["build"])
        self.assertIn("pass_env", b["config"]["sandbox"])
        self.assertTrue((layout.spec_dir / "SPEC.md").is_file())
        self.assertTrue((layout.spec_dir / "qa_notes.md").is_file(), "frozen spec keeps hidden files")
        with self.assertRaises(FileExistsError):
            build.create_run(self.cfg, str(SMOKE), ["python"], run_id="r1")

    def test_errors(self) -> None:
        with self.assertRaises(ValueError):
            build.create_run(self.cfg, str(SMOKE), [], run_id="r2")
        with self.assertRaises(ValueError):
            build.create_run(self.cfg, str(SMOKE), ["go"], run_id="Bad Id")
        with self.assertRaises(FileNotFoundError):
            build.create_run(self.cfg, str(self.tmp / "nope"), ["go"], run_id="r3")


class LocalBuildEndToEndTest(unittest.TestCase):
    """Full build phase in local mode against fake_claude.py — no cost, no network."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-build-"))
        self.fake_log = self.tmp / "fake.jsonl"
        self.env = mock.patch.dict(os.environ, {
            "FAKE_CLAUDE_SCENARIOS": "python=good,go=nodelivery,rust=buggy,java/build=timeout,kotlin=budget",
            "FAKE_CLAUDE_LOG": str(self.fake_log),
        })
        self.env.start()
        self.techdir = self.tmp / "technologies"
        self.techdir.mkdir()
        (self.techdir / "python.toml").write_text(
            'id = "python"\nlabel = "Python 3"\nhints = "python3 is on PATH."\nsetup = "exit 1"\n'
            'check = "python3 --version"\n')
        self.tpatch = mock.patch.object(technologies, "TECHNOLOGIES_DIR", self.techdir)
        self.tpatch.start()

    def tearDown(self) -> None:
        self.tpatch.stop()
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _invocations(self) -> list[dict]:
        if not self.fake_log.exists():
            return []
        return [json.loads(x) for x in self.fake_log.read_text().splitlines()]

    def test_good_and_nodelivery(self) -> None:
        cfg = _cfg(self.tmp)
        layout = _quiet(build.create_run, cfg, "smoke-wordfreq", ["python", "go"], run_id="e2e")
        statuses = _quiet(build.run_builds, cfg, layout)
        self.assertEqual(statuses, {"python": "succeeded", "go": "failed"})
        run = layout.load_run()
        self.assertEqual(run["build"]["status"], {"python": "succeeded", "go": "failed"})

        for tech in ("python", "go"):
            b = util.read_json(layout.build_json(tech))
            ws = Path(b["workspace"])
            self.assertEqual(ws, layout.build_workspace(tech, "local"))
            self.assertTrue(str(ws).startswith(str(self.tmp / "work")), "local work dirs live outside the repo")
            self.assertFalse((ws / "qa_notes.md").exists())
            self.assertFalse((ws / "harness").exists())
            self.assertTrue((ws / "CLAUDE.md").is_file())
            self.assertTrue((ws / "SPEC.md").is_file())
            self.assertEqual(util.read_json(ws / ".claude" / "settings.json")["enableAllProjectMcpServers"], True)
            self.assertEqual([p["name"] for p in b["phases"]], ["prepare", "build"])
            for phase in ("prepare", "build"):
                self.assertGreater(layout.build_transcript(tech, phase).stat().st_size, 0)
            self.assertTrue(layout.build_sandbox_log(tech).is_file())
            log = util.git(ws, "log", "--format=%s").stdout.split()
            self.assertEqual(log, ["delivery", "seed"])
            self.assertEqual(util.git(ws, "status", "--porcelain").stdout.strip(), "")
            tot = b["totals"]
            self.assertAlmostEqual(tot["total_cost_usd"],
                                   sum(p["total_cost_usd"] for p in b["phases"]), places=6)
            self.assertEqual(tot["num_turns"], sum(p["num_turns"] for p in b["phases"]))
            self.assertGreater(tot["tool_calls"], 0)
            self.assertEqual((b["technology"], b["model"], b["sandbox"]), (tech, "opus", "local"))
            self.assertIsNone(b["error"])
            for key in ("started_at", "finished_at", "artifacts", "extensions", "delivery_problems"):
                self.assertIn(key, b)

        py = util.read_json(layout.build_json("python"))
        self.assertEqual(py["status"], "succeeded")
        self.assertTrue(py["delivery_valid"])
        self.assertEqual(py["delivery_problems"], [])
        self.assertGreater(py["artifacts"]["loc_by_ext"].get(".py", 0), 50)
        self.assertGreaterEqual(py["artifacts"]["test_files"], 1)
        self.assertEqual(py["extensions"], {"skills_added": ["wordfreq-notes"], "agents_added": ["test-writer"],
                                            "mcp_servers": ["wordfreq-docs"],
                                            "plugins_enabled": ["wordfreq-helper@local-marketplace"]})
        go = util.read_json(layout.build_json("go"))
        self.assertFalse(go["delivery_valid"])
        self.assertTrue(any("delivery.json" in p for p in go["delivery_problems"]))
        self.assertNotEqual(go["totals"]["total_cost_usd"], py["totals"]["total_cost_usd"])

        # Session handling: prepare gets a fresh --session-id, build resumes it in a new process,
        # with the .mcp.json written during prepare and the delivery hook enabled.
        inv = [i for i in self._invocations() if i["env"].get("AGENTIC_BENCH_TECH") == "python"]
        prep, bld = inv
        self.assertEqual(prep["env"]["AGENTIC_BENCH_PHASE"], "prepare")
        self.assertEqual(prep["env"]["AGENTIC_BENCH_ENFORCE_DELIVERY"], "0")
        self.assertEqual(bld["env"]["AGENTIC_BENCH_ENFORCE_DELIVERY"], "1")
        self.assertEqual(bld["parsed"]["resume"], prep["parsed"]["session_id"])
        self.assertEqual(py["phases"][1]["session_id"], py["phases"][0]["session_id"])
        self.assertEqual(prep["parsed"]["mcp_configs"], [])
        self.assertEqual(bld["parsed"]["mcp_configs"], [str(Path(py["workspace"]) / ".mcp.json")])
        self.assertTrue(prep["parsed"]["plugin_dirs"][0].endswith("builder-toolkit"))
        self.assertEqual(bld["parsed"]["setting_sources"], "project,local")
        self.assertIn("Python 3", prep["parsed"]["prompt"], "prompt rendered with the profile label")
        self.assertIn("python3 is on PATH.", (Path(py["workspace"]) / "CLAUDE.md").read_text())

        # The fake's good delivery really works: its own tests pass and it follows the spec.
        ws = Path(py["workspace"])
        self.assertEqual(subprocess.run(["bash", str(ws / "scripts" / "build.sh")], capture_output=True).returncode, 0)
        t = subprocess.run(["bash", str(ws / "scripts" / "test.sh")], capture_output=True, text=True)
        self.assertEqual(t.returncode, 0, t.stderr)
        run = lambda *a, stdin=b"": subprocess.run(["bash", str(ws / "scripts" / "run.sh"), *a],  # noqa: E731
                                                   input=stdin, capture_output=True)
        r = run("--top", "2", stdin=b"the cat and The dog\nthe end\n")
        self.assertEqual((r.returncode, r.stdout), (0, b"3\tthe\n1\tand\n"))
        r = run("--format=json", stdin=b"b a")
        self.assertEqual(json.loads(r.stdout), {"total_words": 2, "unique_words": 2,
                                                "top": [{"word": "a", "count": 1}, {"word": "b", "count": 1}]})
        r = run("--top", "0", stdin=b"x")
        self.assertEqual((r.returncode, r.stdout), (2, b""))
        self.assertEqual(run(str(self.tmp)).returncode, 1)

        # Re-running skips finished builds; --force rebuilds from scratch.
        n = len(self._invocations())
        self.assertEqual(_quiet(build.run_builds, cfg, layout), statuses)
        self.assertEqual(len(self._invocations()), n)
        (ws / "stale.txt").write_text("old")
        self.assertEqual(_quiet(build.run_builds, cfg, layout, techs=["python"], force=True),
                         {"python": "succeeded"})
        self.assertEqual(len(self._invocations()), n + 2)
        self.assertFalse((ws / "stale.txt").exists())

        # A new technology can be added to an existing run.
        self.assertEqual(_quiet(build.run_builds, cfg, layout, techs=["rust"]), {"rust": "succeeded"})
        self.assertEqual([t["id"] for t in layout.load_run()["technologies"]], ["python", "go", "rust"])

    def test_timeout_budget_and_no_prepare(self) -> None:
        cfg = _cfg(self.tmp, "build.build.timeout_minutes=0.04", "build.max_parallel=3")
        layout = _quiet(build.create_run, cfg, "smoke-wordfreq", ["java", "kotlin"], run_id="limits")
        statuses = _quiet(build.run_builds, cfg, layout)
        self.assertEqual(statuses, {"java": "timeout", "kotlin": "budget_exceeded"})
        java = util.read_json(layout.build_json("java"))
        self.assertTrue(java["phases"][-1]["timed_out"])
        self.assertEqual(java["phases"][0]["subtype"], "success")
        kotlin = util.read_json(layout.build_json("kotlin"))
        self.assertEqual(kotlin["phases"][-1]["subtype"], "error_max_budget_usd")

        cfg2 = _cfg(self.tmp, "build.self_tooling_phase=false", "build.enforce_delivery_hook=false")
        layout2 = _quiet(build.create_run, cfg2, "smoke-wordfreq", ["python"], run_id="noprep")
        self.assertEqual(_quiet(build.run_builds, cfg2, layout2), {"python": "succeeded"})
        b = util.read_json(layout2.build_json("python"))
        self.assertEqual([p["name"] for p in b["phases"]], ["build"])
        self.assertEqual(b["extensions"]["skills_added"], [])
        inv = [i for i in self._invocations() if "noprep" in i["cwd"]]
        self.assertEqual(len(inv), 1)
        self.assertIsNone(inv[0]["parsed"].get("resume"))
        self.assertTrue(inv[0]["parsed"].get("session_id"))
        self.assertEqual(inv[0]["env"]["AGENTIC_BENCH_ENFORCE_DELIVERY"], "0")

    def test_one_failing_tech_never_crashes_the_others(self) -> None:
        cfg = _cfg(self.tmp)
        layout = _quiet(build.create_run, cfg, "smoke-wordfreq", ["python", "go"], run_id="iso")
        real = build.run_claude

        def flaky(cfg_, sb, **kw):
            if kw.get("tech") == "go":
                raise RuntimeError("simulated sandbox explosion")
            return real(cfg_, sb, **kw)
        with mock.patch.object(build, "run_claude", side_effect=flaky):
            statuses = _quiet(build.run_builds, cfg, layout)
        self.assertEqual(statuses, {"python": "succeeded", "go": "failed"})
        go = util.read_json(layout.build_json("go"))
        self.assertIn("simulated sandbox explosion", go["error"])
        self.assertEqual(go["status"], "failed")
        self.assertIn("simulated sandbox explosion", layout.build_sandbox_log("go").read_text())

        with mock.patch.object(build, "build_one", side_effect=KeyError("boom")):
            self.assertEqual(_quiet(build.run_builds, cfg, layout, techs=["go"], force=True), {"go": "failed"})
        self.assertIn("boom", util.read_json(layout.build_json("go"))["error"])

    def test_local_mode_refused_without_opt_in(self) -> None:
        cfg = _cfg(self.tmp, "sandbox.local_allow_bypass=false")
        layout = _quiet(build.create_run, cfg, "smoke-wordfreq", ["python"], run_id="refuse")
        self.assertEqual(_quiet(build.run_builds, cfg, layout), {"python": "failed"})
        b = util.read_json(layout.build_json("python"))
        self.assertIn("local_allow_bypass", b["error"])
        self.assertEqual(self._invocations(), [])


DOCKER_TEST_IMAGE = os.environ.get("ABENCH_TEST_DOCKER_IMAGE", "agentic-bench:latest")


def _docker_image_available(image: str) -> bool:
    try:
        if subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode != 0:
            return False
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(_docker_image_available(DOCKER_TEST_IMAGE), f"docker or {DOCKER_TEST_IMAGE} unavailable")
class DockerBuildTest(unittest.TestCase):
    """build_one in docker mode with fake_claude.py running inside the container (needs python3 in the image)."""

    def test_docker_build(self) -> None:
        from agentic_bench import config
        tmp = Path(tempfile.mkdtemp(prefix="abench-dbuild-"))
        try:
            plugins = tmp / "plugins"
            shutil.copytree(config.BUILDER_TOOLKIT, plugins / "builder-toolkit")
            shutil.copy2(FAKE, plugins / "fake_claude.py")
            cfg = load_config(overrides=[
                f'paths.runs_dir="{tmp / "runs"}"', 'sandbox.mode="docker"',
                f'sandbox.image="{DOCKER_TEST_IMAGE}"', "sandbox.cpus=1", 'sandbox.memory="1g"',
                'sandbox.pass_env=["FAKE_CLAUDE_SCENARIOS"]',
                f'claude.bin="{config.CONTAINER_PLUGINS_DIR}/fake_claude.py"', "build.max_parallel=2",
            ])
            with mock.patch.object(config, "PLUGINS_DIR", plugins), \
                    mock.patch.dict(os.environ, {"FAKE_CLAUDE_SCENARIOS": "python=good,go=nodelivery"}):
                layout = _quiet(build.create_run, cfg, "smoke-wordfreq", ["python", "go"], run_id="dk")
                statuses = _quiet(build.run_builds, cfg, layout)
            self.assertEqual(statuses, {"python": "succeeded", "go": "failed"},
                             layout.build_sandbox_log("python").read_text()[-3000:])
            b = util.read_json(layout.build_json("python"))
            self.assertEqual(b["sandbox"], "docker")
            ws = Path(b["workspace"])
            self.assertEqual(ws, layout.build_dir("python") / "workspace", "docker work root = run dir")
            self.assertEqual((ws / "delivery.json").stat().st_uid, os.getuid(), "host user owns the delivery")
            self.assertEqual(b["phases"][1]["mcp_config"], "/work/.mcp.json")
            self.assertEqual(b["extensions"]["skills_added"], ["wordfreq-notes"])
            ps = subprocess.run(["docker", "ps", "-a", "-q", "-f", "name=abench-dk-build-"],
                                capture_output=True, text=True)
            self.assertEqual(ps.stdout.strip(), "", "containers removed")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
