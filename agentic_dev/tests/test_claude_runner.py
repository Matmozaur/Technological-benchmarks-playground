"""claude_runner.py (argv, stream parsing, totals, run_claude) and the QA side of tests/fake_claude.py."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_bench import util  # noqa: E402
from agentic_bench.claude_runner import build_argv, parse_stream, run_claude, sum_phases  # noqa: E402
from agentic_bench.config import load_config  # noqa: E402
from agentic_bench.sandbox import DockerSandbox, open_sandbox  # noqa: E402

TESTS = Path(__file__).resolve().parent
FAKE = TESTS / "fake_claude.py"
AGENTIC_DEV = TESTS.parent
SMOKE_SPEC = AGENTIC_DEV / "specs" / "smoke-wordfreq" / "SPEC.md"


def _argv(cfg: dict, **kw) -> list[str]:
    base = dict(prompt="do it", model="opus", plugin_dir="/p/builder-toolkit", max_turns=30,
                max_budget_usd=2.5, session_id="sid-1", resume=None, effort="", mcp_config=None,
                mode="docker")
    base.update(kw)
    return build_argv(cfg, **base)


class BuildArgvTest(unittest.TestCase):
    def test_docker(self) -> None:
        cfg = load_config()
        argv = _argv(cfg)
        self.assertEqual(argv, [
            "claude", "-p", "do it", "--model", "opus", "--output-format", "stream-json", "--verbose",
            "--permission-mode", "bypassPermissions", "--max-turns", "30", "--max-budget-usd", "2.5",
            "--plugin-dir", "/p/builder-toolkit", "--strict-mcp-config", "--session-id", "sid-1",
        ])
        self.assertNotIn("--setting-sources", argv)
        self.assertNotIn("--effort", argv)
        self.assertNotIn("--mcp-config", argv)

    def test_local_effort_mcp_resume_extra(self) -> None:
        cfg = load_config(overrides=['claude.bin="/opt/fake"', 'claude.extra_args=["--debug", "x"]',
                                     'sandbox.local_setting_sources="project"'])
        argv = _argv(cfg, mode="local", effort="high", mcp_config="/w/.mcp.json", resume="sid-0",
                     session_id="ignored", max_budget_usd=25)
        self.assertEqual(argv[0], "/opt/fake")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--mcp-config") + 1], "/w/.mcp.json")
        self.assertEqual(argv[argv.index("--resume") + 1], "sid-0")
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "25")
        self.assertNotIn("--session-id", argv)
        self.assertEqual(argv[-2:], ["--debug", "x"])

    def test_prompt_starting_with_dash(self) -> None:
        argv = _argv(load_config(), prompt="--not-a-flag")
        self.assertFalse(argv[2].startswith("-"))


def _lines(*objs) -> list[str]:
    return [o if isinstance(o, str) else json.dumps(o) for o in objs]


ASSISTANT = lambda mid, *blocks, usage=None, parent=None: {  # noqa: E731
    "type": "assistant", "parent_tool_use_id": parent,
    "message": {"id": mid, "content": list(blocks), "usage": usage or {}}}
TOOL = lambda name: {"type": "tool_use", "id": f"t-{name}", "name": name, "input": {}}  # noqa: E731
RESULT_BLOCK = lambda err=False: {"type": "tool_result", "tool_use_id": "t", "content": "x", "is_error": err}  # noqa: E731
USER = lambda *blocks: {"type": "user", "message": {"role": "user", "content": list(blocks)}}  # noqa: E731


class ParseStreamTest(unittest.TestCase):
    def test_full_stream(self) -> None:
        m = parse_stream(_lines(
            {"type": "system", "subtype": "init", "session_id": "s1", "model": "opus"},
            ASSISTANT("m1", {"type": "text", "text": "hi"}, TOOL("Bash")),
            USER(RESULT_BLOCK()),
            ASSISTANT("m2", TOOL("Write"), TOOL("Bash")),
            USER(RESULT_BLOCK(), RESULT_BLOCK(True)),
            ASSISTANT("sub1", TOOL("Read"), parent="t-Task"),
            USER({"type": "text", "text": "not a tool result"}),
            {"type": "user", "message": {"role": "user", "content": "plain string prompt"}},
            {"type": "result", "subtype": "success", "is_error": False, "num_turns": 7,
             "duration_ms": 1200, "duration_api_ms": 900, "total_cost_usd": 0.42,
             "usage": {"input_tokens": 10, "output_tokens": 20, "cache_creation_input_tokens": 30,
                       "cache_read_input_tokens": 40, "server_tool_use": {"web_search_requests": 0}},
             "modelUsage": {"opus": {"costUSD": 0.42}}, "permission_denials": [{"tool": "x"}, {"tool": "y"}],
             "session_id": "s1-final", "result": "x" * 5000},
        ))
        self.assertEqual(m["subtype"], "success")
        self.assertFalse(m["is_error"])
        self.assertEqual(m["tool_calls"], {"Bash": 2, "Read": 1, "Write": 1})
        self.assertEqual((m["tool_results"], m["tool_errors"]), (3, 1))
        self.assertEqual(m["num_turns"], 7)
        self.assertEqual(m["total_cost_usd"], 0.42)
        self.assertEqual(m["usage"], {"input_tokens": 10, "output_tokens": 20,
                                      "cache_creation_input_tokens": 30, "cache_read_input_tokens": 40})
        self.assertEqual(m["model_usage"], {"opus": {"costUSD": 0.42}})
        self.assertEqual(m["permission_denials"], 2)
        self.assertEqual(m["session_id"], "s1-final")
        self.assertLessEqual(len(m["result_text"]), 4000)
        self.assertEqual((m["duration_ms"], m["duration_api_ms"]), (1200, 900))
        self.assertTrue(m["session_initialized"])

    def test_malformed_and_missing_fields(self) -> None:
        m = parse_stream(_lines(
            "not json at all", "", "[1, 2]", '{"type": "assistant", "message": "weird"}',
            ASSISTANT("m1", TOOL("Edit"), "junk-block"),
            ASSISTANT("m1", TOOL("Edit")),               # same message id: one turn, two tool_use blocks
            ASSISTANT("m2", {"type": "text", "text": "done"}),
            {"type": "result", "subtype": "error_max_turns", "is_error": True, "total_cost_usd": "bad",
             "permission_denials": 3},
        ))
        self.assertEqual(m["subtype"], "error_max_turns")
        self.assertTrue(m["is_error"])
        self.assertEqual(m["num_turns"], 3, "falls back to the number of assistant messages")
        self.assertEqual(m["tool_calls"], {"Edit": 2})
        self.assertEqual(m["total_cost_usd"], 0.0)
        self.assertEqual(m["usage"]["input_tokens"], 0)
        self.assertEqual(m["permission_denials"], 3)
        self.assertEqual(m["malformed_lines"], 2)
        self.assertIsNone(m["session_id"])
        self.assertFalse(m["session_initialized"])

    def test_no_result(self) -> None:
        m = parse_stream(_lines(
            {"type": "system", "subtype": "init", "session_id": "s9"},
            ASSISTANT("a", TOOL("Bash"), usage={"input_tokens": 5, "output_tokens": 7}),
            ASSISTANT("a", TOOL("Bash"), usage={"input_tokens": 5, "output_tokens": 9}),
            ASSISTANT("b", usage={"input_tokens": 1, "output_tokens": 1}),
        ))
        self.assertEqual(m["subtype"], "no_result")
        self.assertTrue(m["is_error"])
        self.assertEqual(m["session_id"], "s9")
        self.assertEqual(m["num_turns"], 2)
        self.assertEqual(m["usage"]["input_tokens"], 6, "usage estimated per unique message id")
        self.assertEqual(m["usage"]["output_tokens"], 10)
        self.assertEqual(m["usage_source"], "assistant_messages")
        self.assertEqual(parse_stream([])["subtype"], "no_result")

    def test_sum_phases(self) -> None:
        p1 = {"wall_clock_s": 1.5, "duration_api_ms": 100, "num_turns": 3, "total_cost_usd": 0.1,
              "usage": {"input_tokens": 1, "output_tokens": 2, "cache_creation_input_tokens": 3,
                        "cache_read_input_tokens": 4},
              "tool_calls": {"Bash": 2, "Write": 1}, "tool_errors": 1, "tool_results": 3}
        p2 = {"wall_clock_s": 2.25, "num_turns": 4, "total_cost_usd": 0.2, "usage": {"input_tokens": 10},
              "tool_calls": {"Read": 4}, "tool_results": 4}
        t = sum_phases([p1, p2, {}, "junk"])
        self.assertEqual(t, {
            "wall_clock_s": 3.75, "duration_api_ms": 100, "num_turns": 7, "total_cost_usd": 0.3,
            "input_tokens": 11, "output_tokens": 2, "cache_creation_input_tokens": 3,
            "cache_read_input_tokens": 4, "tool_calls": 7, "tool_errors": 1, "tool_results": 7,
        })
        self.assertEqual(sum_phases([])["total_cost_usd"], 0.0)


class RunClaudeTest(unittest.TestCase):
    """run_claude() in a LocalSandbox against tests/fake_claude.py."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-rc-"))
        self.work = self.tmp / "work"
        self.work.mkdir()
        shutil.copy(SMOKE_SPEC, self.work / "SPEC.md")
        self.fake_log = self.tmp / "fake.jsonl"
        self.env = mock.patch.dict(os.environ, {"FAKE_CLAUDE_LOG": str(self.fake_log),
                                                "FAKE_CLAUDE_SCENARIOS": "python=good"})
        self.env.start()
        self.cfg = load_config(overrides=['sandbox.mode="local"', "sandbox.local_allow_bypass=true",
                                          f'claude.bin="{FAKE}"'])

    def tearDown(self) -> None:
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, cfg=None, **kw) -> dict:
        args = dict(prompt="Implement SPEC.md", role="builder", phase="build", model="opus",
                    plugin="builder-toolkit", max_turns=50, max_budget_usd=5.0, timeout_s=60,
                    transcript_path=self.tmp / "t.jsonl", tech="python")
        args.update(kw)
        with open_sandbox(cfg or self.cfg, name="rc", workdir=self.work, log_path=self.tmp / "sb.log") as sb:
            return run_claude(cfg or self.cfg, sb, **args)

    def _invocations(self) -> list[dict]:
        return [json.loads(x) for x in self.fake_log.read_text().splitlines()]

    def test_build_success(self) -> None:
        m = self._run(enforce_delivery=True, extra_env={"EXTRA_X": "y"}, effort="low")
        self.assertEqual(m["name"], "build")
        self.assertEqual(m["subtype"], "success")
        self.assertFalse(m["is_error"])
        self.assertEqual(m["exit_code"], 0)
        self.assertFalse(m["timed_out"])
        self.assertGreater(m["total_cost_usd"], 0)
        self.assertGreater(m["num_turns"], 0)
        self.assertGreater(m["tool_results"], 0)
        self.assertGreaterEqual(m["tool_errors"], 1)
        self.assertIn("Write", m["tool_calls"])
        self.assertGreater(m["usage"]["output_tokens"], 0)
        self.assertGreater(m["wall_clock_s"], 0)
        for key in ("session_id", "model", "duration_ms", "duration_api_ms", "model_usage",
                    "permission_denials", "result_text"):
            self.assertIn(key, m)
        self.assertTrue((self.work / "delivery.json").exists())

        transcript = (self.tmp / "t.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(transcript[0])["subtype"], "init")
        self.assertEqual(json.loads(transcript[-1])["type"], "result")
        self.assertEqual(parse_stream(transcript)["total_cost_usd"], m["total_cost_usd"])

        inv = self._invocations()[-1]
        env = inv["env"]
        self.assertEqual(env["AGENTIC_BENCH"], "1")
        self.assertEqual(env["AGENTIC_BENCH_ROLE"], "builder")
        self.assertEqual(env["AGENTIC_BENCH_PHASE"], "build")
        self.assertEqual(env["AGENTIC_BENCH_TECH"], "python")
        self.assertEqual(env["AGENTIC_BENCH_ENFORCE_DELIVERY"], "1")
        self.assertEqual(inv["cwd"], str(self.work))
        self.assertEqual(inv["parsed"]["session_id"], m["session_id"])
        self.assertEqual(inv["parsed"]["effort"], "low")
        self.assertEqual(inv["parsed"]["setting_sources"], "project,local")
        self.assertEqual(inv["parsed"]["permission_mode"], "bypassPermissions")
        self.assertNotIn("CLAUDECODE", inv["claude_env"], "operator session vars are stripped")

    def test_session_resume_and_mcp(self) -> None:
        m1 = self._run(phase="prepare")
        self.assertTrue((self.work / ".mcp.json").exists(), "prepare writes .mcp.json")
        m2 = self._run(resume=m1["session_id"])
        self.assertEqual(m2["session_id"], m1["session_id"])
        inv = self._invocations()
        self.assertIsNone(inv[0]["parsed"].get("resume"))
        self.assertEqual(inv[0]["parsed"]["mcp_configs"], [])
        self.assertEqual(inv[1]["parsed"]["resume"], m1["session_id"])
        self.assertEqual(inv[1]["parsed"]["mcp_configs"], [str(self.work / ".mcp.json")])
        self.assertEqual(m2["mcp_config"], str(self.work / ".mcp.json"))
        self.assertEqual(len((self.tmp / "t.jsonl").read_text().splitlines()),
                         m1["stream_lines"] + m2["stream_lines"], "transcript is appended")

    def test_local_refused_without_opt_in(self) -> None:
        cfg = load_config(overrides=['sandbox.mode="local"', f'claude.bin="{FAKE}"'])
        with self.assertRaisesRegex(RuntimeError, "local_allow_bypass"):
            self._run(cfg=cfg)
        self.assertFalse(self.fake_log.exists())

    def test_timeout(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_SCENARIOS": "python=timeout"}):
            t0 = time.monotonic()
            m = self._run(timeout_s=2)
        self.assertLess(time.monotonic() - t0, 20)
        self.assertEqual(m["subtype"], "timeout")
        self.assertTrue(m["timed_out"])
        self.assertTrue(m["is_error"])
        self.assertTrue(m["session_initialized"])
        self.assertGreater(m["usage"]["output_tokens"], 0, "usage estimated from partial transcript")

    def test_budget_and_missing_binary(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_SCENARIOS": "python=budget"}):
            m = self._run()
        self.assertEqual(m["subtype"], "error_max_budget_usd")
        self.assertTrue(m["is_error"])
        self.assertEqual(m["exit_code"], 1)
        self.assertGreaterEqual(m["total_cost_usd"], 5.0)

        cfg = load_config(overrides=['sandbox.mode="local"', "sandbox.local_allow_bypass=true",
                                     'claude.bin="/nonexistent/claude"'])
        m = self._run(cfg=cfg)
        self.assertEqual(m["subtype"], "no_result")
        self.assertEqual(m["exit_code"], 127)
        self.assertIn("error", m)

    def test_docker_mcp_path_is_container_side(self) -> None:
        (self.work / ".mcp.json").write_text("{}")
        cfg = load_config()
        sb = DockerSandbox(cfg, name="x", workdir=self.work, log_path=self.tmp / "l")
        captured = {}

        def fake_exec(argv, **kw):
            captured["argv"], captured["kw"] = argv, kw
            from agentic_bench.sandbox import ExecResult
            return ExecResult(0, False, 0.1, "", "")
        sb.exec = fake_exec
        m = run_claude(cfg, sb, prompt="p", role="qa", phase="evaluate", model="sonnet", plugin="qa-toolkit",
                       max_turns=5, max_budget_usd=1, timeout_s=10, transcript_path=self.tmp / "d.jsonl")
        argv = captured["argv"]
        self.assertEqual(argv[argv.index("--mcp-config") + 1], "/work/.mcp.json")
        self.assertEqual(argv[argv.index("--plugin-dir") + 1], "/opt/agentic-bench/plugins/qa-toolkit")
        self.assertNotIn("--setting-sources", argv)
        self.assertNotIn("AGENTIC_BENCH_TECH", captured["kw"]["env"])
        self.assertEqual(captured["kw"]["env"]["AGENTIC_BENCH_ENFORCE_DELIVERY"], "0")
        self.assertEqual(m["subtype"], "no_result")
        self.assertEqual(m["session_id"], argv[argv.index("--session-id") + 1])


class FakeClaudeQATest(unittest.TestCase):
    """The QA-side scripted behaviour of fake_claude.py (used by the end-to-end tests)."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-fakeqa-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake(self, cwd: Path, role: str, phase: str, tech: str | None = None, scenarios: str = "",
              extra: list[str] | None = None, prompt: str = "go") -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "FAKE_CLAUDE"))}
        env.update({"AGENTIC_BENCH_ROLE": role, "AGENTIC_BENCH_PHASE": phase,
                    "FAKE_CLAUDE_SCENARIOS": scenarios, "HARNESS_PERF_SCALE": "0.05"})
        if tech:
            env["AGENTIC_BENCH_TECH"] = tech
        argv = [str(FAKE), "-p", prompt, "--output-format", "stream-json", "--verbose", *(extra or [])]
        return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=120,
                              stdin=subprocess.DEVNULL)

    def _deliver(self, scenario: str) -> Path:
        ws = self.tmp / f"ws-{scenario}"
        ws.mkdir()
        shutil.copy(SMOKE_SPEC, ws / "SPEC.md")
        r = self._fake(ws, "builder", "build", "t", f"t={scenario}")
        self.assertEqual(r.returncode, 0, r.stderr)
        return ws

    def test_version_and_stream(self) -> None:
        out = subprocess.run([str(FAKE), "--version"], capture_output=True, text=True)
        self.assertIn("fake", out.stdout)
        r = self._fake(self.tmp, "x", "y")
        msgs = [json.loads(line) for line in r.stdout.splitlines()]
        self.assertEqual(msgs[0]["subtype"], "init")
        self.assertEqual(msgs[-1]["type"], "result")

    def test_plan_harness_against_good_and_buggy(self) -> None:
        plan = self.tmp / "plan"
        plan.mkdir()
        shutil.copy(SMOKE_SPEC, plan / "SPEC.md")
        r = self._fake(plan, "qa", "plan")
        self.assertEqual(r.returncode, 0, r.stderr)
        for f in ("TEST_PLAN.md", "CHANGE_REQUEST.md", "harness/run_acceptance.sh", "harness/run_perf.sh"):
            self.assertTrue((plan / f).is_file(), f)
        results = {}
        for scenario in ("good", "buggy", "nodelivery"):
            ws = self._deliver(scenario)
            out = self.tmp / f"res-{scenario}"
            for script in ("run_acceptance.sh", "run_perf.sh"):
                p = subprocess.run(["bash", str(plan / "harness" / script), str(ws), str(out)],
                                   capture_output=True, text=True, timeout=300)
                self.assertEqual(p.returncode, 0, p.stderr)
            acc = util.read_json(out / "acceptance.json")
            perf = util.read_json(out / "perf.json")
            self.assertEqual(acc["schema_version"], "1.0")
            self.assertEqual(acc["total"], acc["passed"] + acc["failed"] + acc["errored"] + acc["skipped"])
            for t in acc["tests"]:
                self.assertEqual(set(t), {"id", "requirements", "tags", "status", "duration_s", "message"})
            self.assertEqual({m["kind"] for m in perf["metrics"]}, {"performance", "resource"})
            results[scenario] = (acc, perf)
        good, buggy, nod = (results[s][0] for s in ("good", "buggy", "nodelivery"))
        self.assertEqual(good["passed"], good["total"], [t for t in good["tests"] if t["status"] != "passed"])
        failed = {t["id"] for t in buggy["tests"] if t["status"] == "failed"}
        self.assertEqual(failed, {"cli.basic_text", "cli.ties_by_word", "cli.usage_errors"})
        self.assertEqual(nod["errored"], nod["total"])
        self.assertTrue(all(m["value"] is not None for m in results["good"][1]["metrics"]))
        self.assertTrue(all(m["value"] is None and m["error"] for m in results["nodelivery"][1]["metrics"]))

    def _qa_dir(self, scenario: str) -> Path:
        d = self.tmp / f"qa-{scenario}"
        (d / "harness_results").mkdir(parents=True)
        (d / "probe").mkdir()
        shutil.copy(SMOKE_SPEC, d / "SPEC.md")
        (d / "probe" / "wordfreq.py").write_text("print('x')\n")
        util.write_json(d / "harness_results" / "acceptance.json", {
            "schema_version": "1.0", "total": 2, "passed": 1, "failed": 1, "errored": 0, "skipped": 0,
            "duration_s": 1, "tests": [
                {"id": "a", "requirements": ["FR-1"], "tags": [], "status": "passed", "duration_s": 0, "message": ""},
                {"id": "b", "requirements": ["FR-3"], "tags": [], "status": "failed", "duration_s": 0, "message": ""},
            ]})
        return d

    def _validate(self, card: dict, tech: str) -> list[str]:
        try:
            from agentic_bench import scorecard
        except ImportError:
            self.skipTest("agentic_bench.scorecard not available")
        import tomllib
        with open(AGENTIC_DEV / "rubric" / "rubric.toml", "rb") as f:
            cats = tomllib.load(f)["category"]
        from agentic_bench.spec import parse_requirements
        ids = [r.id for r in parse_requirements(SMOKE_SPEC.read_text(encoding="utf-8"))]
        return scorecard.validate(card, ids, [c["id"] for c in cats if c["source"] in ("qa", "blend")],
                                  all_category_ids=[c["id"] for c in cats], technology=tech)

    def test_evaluate_scorecards(self) -> None:
        cards = {}
        for scenario in ("good", "buggy"):
            d = self._qa_dir(scenario)
            r = self._fake(d, "qa", "evaluate", "go", f"go={scenario}")
            self.assertEqual(r.returncode, 0, r.stderr)
            card = util.read_json(d / "scorecard.json")
            self.assertEqual(self._validate(card, "go"), [])
            self.assertTrue((d / "QA_REPORT.md").is_file())
            self.assertTrue(any((d / "evidence").iterdir()))
            self.assertIn("QA probe", (d / "probe" / "wordfreq.py").read_text())
            statuses = {r["id"]: r["status"] for r in card["requirements"]}
            self.assertEqual((statuses["FR-1"], statuses["FR-3"]), ("pass", "fail"))
            self.assertEqual(card["scores"]["functional_correctness"]["score"], 5.0)
            cards[scenario] = card
        mean = lambda c: sum(v["score"] for v in c["scores"].values()) / len(c["scores"])  # noqa: E731
        self.assertGreater(mean(cards["good"]), mean(cards["buggy"]))

    def test_badcard_repair(self) -> None:
        d = self._qa_dir("badcard")
        self._fake(d, "qa", "evaluate", "rust", "rust=badcard")
        self.assertNotEqual(self._validate(util.read_json(d / "scorecard.json"), "rust"), [])
        r = self._fake(d, "qa", "evaluate", "rust", "rust=badcard", extra=["--resume", "abc"],
                       prompt="scorecard.json is invalid: ...")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._validate(util.read_json(d / "scorecard.json"), "rust"), [])

    def test_calibrate(self) -> None:
        d = self.tmp / "cal"
        (d / "scorecards").mkdir(parents=True)
        for t in ("python", "go"):
            util.write_json(d / "scorecards" / f"{t}.json", {"technology": t})
        r = self._fake(d, "qa", "calibrate")
        self.assertEqual(r.returncode, 0, r.stderr)
        cal = util.read_json(d / "calibration.json")
        self.assertEqual(cal["schema_version"], "1.0")
        self.assertEqual(cal["adjustments"][0]["technology"], "go")
        self.assertEqual(cal["harness_exclusions"], [])
        self.assertTrue(cal["commentary"])

    def test_scenario_keys(self) -> None:
        d = self.tmp / "s"
        d.mkdir()
        log = self.tmp / "log.jsonl"
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_LOG": str(log)}):
            for phase in ("evaluate", "plan"):
                env_s = "go/evaluate=buggy,go=good,*=nodelivery"
                env = dict(os.environ, AGENTIC_BENCH_ROLE="none", AGENTIC_BENCH_PHASE=phase,
                           AGENTIC_BENCH_TECH="go", FAKE_CLAUDE_SCENARIOS=env_s)
                subprocess.run([str(FAKE), "-p", "x"], cwd=d, env=env, capture_output=True, timeout=60)
        self.assertEqual([json.loads(x)["scenario"] for x in log.read_text().splitlines()], ["buggy", "good"])


if __name__ == "__main__":
    unittest.main()
