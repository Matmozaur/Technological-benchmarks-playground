"""End-to-end tests for the bench-results MCP server.

Spawns server.py as a subprocess (stdio transport) against a synthetic repo root
(BENCH_REPO_ROOT) and exercises the protocol and every tool.

    python3 -m unittest tools/bench_mcp/test_server.py -v
    python3 -m unittest discover -s tools/bench_mcp -p 'test_*.py' -v
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE / "server.py"
REAL_RUBRIC = HERE.parent.parent / "agentic_dev" / "rubric" / "rubric.toml"

FALLBACK_RUBRIC = """
version = "1.0"
default_profile = "agentic_fit"
[objective]
points_per_doubling = 2.5
[[category]]
id = "functional_correctness"
name = "Functional correctness"
source = "blend"
objective_weight = 0.6
summary = "Correct behaviour."
[[category]]
id = "token_cost"
name = "Token cost"
source = "objective"
summary = "Spend."
[profiles.agentic_fit]
functional_correctness = 14
token_cost = 8
[profiles.cost_sensitive]
functional_correctness = 15
token_cost = 25
"""

RUN1 = "20261224-101500-wordfreq"
RUN2 = "20261224-121500-wordfreq"
RUN_PARTIAL = "20261224-130000-partial"


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def build_json(tech, cost, turns, status="succeeded", problems=()):
    return {"schema_version": "1.0", "technology": tech, "status": status,
            "delivery_valid": not problems, "delivery_problems": list(problems),
            "workspace": "/x", "model": "opus", "sandbox": "docker",
            "phases": [{"name": "prepare", "subtype": "success", "num_turns": 3,
                        "total_cost_usd": 0.5, "wall_clock_s": 30.0, "is_error": False},
                       {"name": "build", "subtype": "success", "num_turns": turns - 3,
                        "total_cost_usd": cost - 0.5, "wall_clock_s": 300.0, "is_error": False}],
            "totals": {"wall_clock_s": 330.0, "duration_api_ms": 1000, "num_turns": turns,
                       "total_cost_usd": cost, "input_tokens": 10, "output_tokens": 20,
                       "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                       "tool_calls": 40, "tool_errors": 2, "tool_results": 40},
            "artifacts": {"files": 10, "loc_total": 500, "loc_by_ext": {".py": 500}, "test_files": 2},
            "extensions": {"skills_added": ["skill:x"], "agents_added": [], "mcp_servers": [],
                           "plugins_enabled": []}}


def scorecard(tech):
    return {
        "schema_version": "1.0", "technology": tech,
        "summary": f"{tech} build is solid but slow on large input.",
        "requirements": [{"id": "FR-1", "status": "pass", "evidence": "harness"},
                         {"id": "FR-2", "status": "partial", "evidence": "unicode folding missing"}],
        "tests_performed": [{"name": "empty stdin", "kind": "invalid_input", "result": "pass", "details": ""},
                            {"name": "1GB input", "kind": "stress", "result": "fail", "details": "OOM"}],
        "issues": [{"severity": "major", "category": "robustness", "title": "OOM on 1GB input",
                    "details": "reads all into memory", "evidence": "evidence/oom.log"},
                   {"severity": "minor", "category": "code_quality", "title": "dead helper",
                    "details": "", "evidence": ""},
                   {"severity": "critical", "category": "security", "title": "path traversal",
                    "details": "", "evidence": "evidence/trav.txt"}],
        "harness_disputes": [{"test_id": "cli.unicode", "reason": "spec does not require NFC"}],
        "extensibility_probe": {"attempted": True, "succeeded": True, "summary": "added --top flag",
                                "difficulty": "easy"},
        "scores": {"functional_correctness": {"score": 8.0, "confidence": "high",
                                              "justification": "most tests pass", "evidence": []}},
        "strengths": ["clear module split"], "weaknesses": ["memory use"],
    }


def scores_json(run_id, overall, calibrated=True):
    techs = {}
    ranking = sorted(overall, key=lambda t: -overall[t])
    for t, v in overall.items():
        techs[t] = {"categories": {
            "functional_correctness": {"score": v, "objective": v, "qa": v, "calibration_delta": 0.0},
            "token_cost": {"score": 10 - v / 2, "objective": 10 - v / 2, "qa": None}},
            "overall": {"agentic_fit": v, "cost_sensitive": v - 1},
            "rank": ranking.index(t) + 1}
    return {"schema_version": "1.0", "run_id": run_id, "calibrated": calibrated,
            "default_profile": "agentic_fit",
            "categories": [{"id": "functional_correctness", "name": "Functional correctness", "source": "blend"},
                           {"id": "token_cost", "name": "Token cost", "source": "objective"}],
            "profiles": {"agentic_fit": {"functional_correctness": 14, "token_cost": 8},
                         "cost_sensitive": {"functional_correctness": 15, "token_cost": 25}},
            "technologies": techs, "ranking": ranking, "warnings": ["single QA model"]}


def make_fake_repo(root: Path) -> None:
    # core_language suite with results
    cl = root / "core_language"
    (cl / "bench").mkdir(parents=True)
    (cl / "README.md").write_text("# core_language\n")
    (cl / "Makefile").write_text("bench:\n\ttrue\n")
    (cl / "bench" / "run_benchmarks.py").write_text("")
    write_json(cl / "results" / "summary.json", {
        "generated": "2026-12-24T10:00:00", "config": {"runs": 3, "warmup": 1},
        "results": {
            "loop": {"python": {"mean": 4.0, "stddev": 0.1, "min": 3.9, "max": 4.1},
                     "c": {"mean": 0.05, "stddev": 0.001, "min": 0.049, "max": 0.051},
                     "go": {"mean": 0.1, "stddev": 0.002, "min": 0.09, "max": 0.11}},
            "concurrency_small": {"c": {"mean": 0.01, "stddev": 0, "min": 0.01, "max": 0.01},
                                  "go": {"mean": 0.02, "stddev": 0, "min": 0.02, "max": 0.02}},
            "concurrency_large": {"c": {"mean": 0.2, "stddev": 0, "min": 0.2, "max": 0.2},
                                  "go": {"mean": 0.1, "stddev": 0, "min": 0.1, "max": 0.1}},
        }})
    # agentic_dev suite
    ad = root / "agentic_dev"
    (ad / "agentic_bench").mkdir(parents=True)
    (ad / "README.md").write_text("# agentic_dev\n")
    (ad / "agentic_bench" / "__main__.py").write_text("")
    (ad / "rubric").mkdir()
    if REAL_RUBRIC.is_file():
        shutil.copy(REAL_RUBRIC, ad / "rubric" / "rubric.toml")
    else:
        (ad / "rubric" / "rubric.toml").write_text(FALLBACK_RUBRIC)
    runs = ad / "runs"
    for run_id, model, overall in ((RUN1, "opus", {"python": 7.5, "go": 8.1}),
                                   (RUN2, "sonnet", {"python": 6.9, "go": 7.0})):
        run = runs / run_id
        write_json(run / "run.json", {
            "schema_version": "1.0", "run_id": run_id, "created_at": "2026-12-24T10:15:00+00:00",
            "spec": {"name": "smoke-wordfreq", "source": "/x", "requirements": []},
            "technologies": [{"id": "python", "label": "Python", "has_profile": True},
                             {"id": "go", "label": "Go", "has_profile": True}],
            "build": {"model": model, "sandbox": "docker", "status": {"python": "succeeded", "go": "succeeded"}},
            "qa": {"model": "sonnet", "sandbox": "docker",
                   "status": {"plan": "succeeded", "python": "succeeded", "go": "succeeded"}}})
        write_json(run / "builds" / "python" / "build.json", build_json("python", 3.0, 50))
        write_json(run / "builds" / "go" / "build.json",
                   build_json("go", 4.5, 70, status="failed", problems=["README.md missing"]))
        for tech in ("python", "go"):
            write_json(run / "qa" / tech / "scorecard.json", scorecard(tech))
            write_json(run / "qa" / tech / "session.json", {"total_cost_usd": 1.25, "num_turns": 30})
            write_json(run / "qa" / tech / "harness_results" / "summary.json",
                       {"acceptance": {"ran": True, "exit_code": 0, "total": 40, "passed": 35,
                                       "failed": 4, "errored": 1, "skipped": 0}})
        write_json(run / "scores.json", scores_json(run_id, overall))
    # A run that only just started: run.json, nothing else. And junk that is not a run.
    write_json(runs / RUN_PARTIAL / "run.json", {
        "run_id": RUN_PARTIAL, "spec": {"name": "partial"},
        "technologies": [{"id": "rust"}], "build": {"model": "opus", "status": {"rust": "running"}}})
    (runs / "not-a-run").mkdir()
    # A secret just outside the runs dir that traversal must not reach.
    write_json(ad / "secret" / "run.json", {"secret": True})


class Server:
    def __init__(self, root: Path):
        env = dict(os.environ, BENCH_REPO_ROOT=str(root), PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen([sys.executable, str(SERVER)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self.next_id = 0

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send_raw(self, text: str):
        self.proc.stdin.write(text.encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def recv(self, timeout=15):
        line = self.lines.get(timeout=timeout)
        if line is None:
            raise AssertionError("server closed stdout")
        return json.loads(line)

    def request(self, method, params=None):
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(json.dumps(msg))
        reply = self.recv()
        assert reply.get("id") == self.next_id, reply
        return reply

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(json.dumps(msg))

    def call(self, name, arguments=None):
        return self.request("tools/call", {"name": name, "arguments": arguments or {}})

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.stdout.close()
            self.proc.stderr.close()


def result_of(reply):
    assert "result" in reply, reply
    return reply["result"]


class ServerTestBase(unittest.TestCase):
    make_repo = True

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        if cls.make_repo:
            make_fake_repo(cls.root)
        cls.server = Server(cls.root)
        init = cls.server.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                 "clientInfo": {"name": "test", "version": "0"}})
        cls.init = init
        cls.server.notify("notifications/initialized")

    @classmethod
    def tearDownClass(cls):
        cls.server.close()
        cls.tmp.cleanup()


class ProtocolTests(ServerTestBase):
    def test_initialize(self):
        res = result_of(self.init)
        self.assertEqual(res["protocolVersion"], "2025-06-18")
        self.assertEqual(res["capabilities"], {"tools": {}})
        self.assertEqual(res["serverInfo"]["name"], "bench-results")
        self.assertTrue(res["serverInfo"]["version"])

    def test_initialize_unknown_version_falls_back(self):
        res = result_of(self.server.request("initialize", {"protocolVersion": "1999-01-01"}))
        self.assertEqual(res["protocolVersion"], "2025-06-18")
        res = result_of(self.server.request("initialize", {"protocolVersion": "2024-11-05"}))
        self.assertEqual(res["protocolVersion"], "2024-11-05")

    def test_notification_gets_no_reply(self):
        self.server.notify("notifications/initialized")
        self.server.notify("notifications/cancelled", {"requestId": 99})
        reply = self.server.request("ping")  # the very next line must be the ping reply
        self.assertEqual(result_of(reply), {})

    def test_tools_list(self):
        tools = result_of(self.server.request("tools/list"))["tools"]
        names = {t["name"] for t in tools}
        self.assertEqual(names, {"list_suites", "core_language_results", "agentic_list_runs",
                                 "agentic_run_status", "agentic_scores", "agentic_scorecard",
                                 "agentic_compare_runs", "agentic_rubric"})
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object", t["name"])
            self.assertGreater(len(t["description"]), 40, t["name"])
            self.assertTrue(t["annotations"]["readOnlyHint"])

    def test_unknown_method(self):
        reply = self.server.request("resources/list")
        self.assertEqual(reply["error"]["code"], -32601)

    def test_unknown_tool(self):
        self.assertEqual(self.server.call("nope")["error"]["code"], -32602)

    def test_bad_params(self):
        self.assertEqual(self.server.call("agentic_run_status")["error"]["code"], -32602)
        self.assertEqual(self.server.call("agentic_run_status", {"run_id": 5})["error"]["code"], -32602)
        self.assertEqual(self.server.call("list_suites", {"bogus": 1})["error"]["code"], -32602)
        self.assertEqual(self.server.call("agentic_compare_runs", {"run_ids": []})["error"]["code"], -32602)
        self.assertEqual(self.server.request("tools/call", {"name": "list_suites", "arguments": [1]})
                         ["error"]["code"], -32602)

    def test_parse_error_and_invalid_request(self):
        self.server.send_raw("{not json")
        self.assertEqual(self.server.recv()["error"]["code"], -32700)
        self.server.send_raw(json.dumps({"jsonrpc": "1.0", "id": 77, "method": "ping"}))
        reply = self.server.recv()
        self.assertEqual((reply["id"], reply["error"]["code"]), (77, -32600))
        self.assertEqual(result_of(self.server.request("ping")), {})  # still alive

    def test_path_traversal_rejected(self):
        for bad in ("../secret", "..", "../../etc", "a/b", "/etc", ".hidden", ""):
            reply = self.server.call("agentic_run_status", {"run_id": bad})
            self.assertEqual(reply.get("error", {}).get("code"), -32602, (bad, reply))
        reply = self.server.call("agentic_scorecard", {"run_id": RUN1, "technology": "../../secret"})
        self.assertEqual(reply["error"]["code"], -32602)
        reply = self.server.call("agentic_compare_runs", {"run_ids": [RUN1, "../secret"]})
        self.assertEqual(reply["error"]["code"], -32602)


class ToolTests(ServerTestBase):
    def tool(self, name, arguments=None, expect_error=False):
        res = result_of(self.server.call(name, arguments))
        self.assertEqual(res["isError"], expect_error, res["content"][0]["text"])
        self.assertEqual(res["content"][0]["type"], "text")
        self.assertIsInstance(res["structuredContent"], dict)
        return res["content"][0]["text"], res["structuredContent"]

    def test_list_suites(self):
        text, data = self.tool("list_suites")
        by_name = {s["name"]: s for s in data["suites"]}
        self.assertEqual(set(by_name), {"core_language", "agentic_dev"})
        self.assertTrue(by_name["core_language"]["results"]["summary_json"])
        self.assertEqual(by_name["agentic_dev"]["results"]["runs"], 3)
        self.assertEqual(by_name["agentic_dev"]["results"]["scored_runs"], 2)
        self.assertIn("core_language", text)

    def test_core_language_results(self):
        text, data = self.tool("core_language_results")
        loop = data["tasks"]["loop"]["languages"]
        self.assertEqual([r["language"] for r in loop], ["c", "go", "python"])
        self.assertEqual(loop[0]["ratio_to_fastest"], 1.0)
        self.assertEqual(loop[2]["ratio_to_fastest"], 80.0)
        self.assertIn("| 1 | c |", text)

    def test_core_language_results_task_filter(self):
        _, data = self.tool("core_language_results", {"task": "concurrency"})
        self.assertEqual(set(data["tasks"]), {"concurrency_small", "concurrency_large"})
        self.assertEqual(data["tasks"]["concurrency_large"]["fastest"], "go")
        _, data = self.tool("core_language_results", {"task": "loop"})
        self.assertEqual(set(data["tasks"]), {"loop"})
        text, _ = self.tool("core_language_results", {"task": "matmul"}, expect_error=True)
        self.assertIn("available", text)

    def test_agentic_list_runs(self):
        text, data = self.tool("agentic_list_runs")
        ids = [r["run_id"] for r in data["runs"]]
        self.assertEqual(ids, [RUN_PARTIAL, RUN2, RUN1])  # newest first, junk dir ignored
        r1 = next(r for r in data["runs"] if r["run_id"] == RUN1)
        self.assertEqual(r1["technologies"], ["python", "go"])
        self.assertEqual((r1["builder_model"], r1["qa_model"]), ("opus", "sonnet"))
        self.assertTrue(r1["has_scores"])
        self.assertEqual(r1["ranking"], ["go", "python"])
        partial = data["runs"][0]
        self.assertFalse(partial["has_scores"])
        self.assertIsNone(partial["qa_model"])

    def test_agentic_run_status(self):
        text, data = self.tool("agentic_run_status", {"run_id": RUN1})
        go = data["technologies"]["go"]
        self.assertEqual(go["build_status"], "failed")
        self.assertFalse(go["delivery_valid"])
        self.assertEqual(go["totals"]["num_turns"], 70)
        self.assertEqual(go["qa"]["acceptance"]["passed"], 35)
        self.assertTrue(go["qa"]["scorecard"])
        self.assertAlmostEqual(data["build_totals"]["total_cost_usd"], 7.5)
        self.assertIn("README.md missing", text)

    def test_agentic_run_status_partial_and_missing(self):
        _, data = self.tool("agentic_run_status", {"run_id": RUN_PARTIAL})
        self.assertFalse(data["technologies"]["rust"]["build_json"])
        self.assertEqual(data["technologies"]["rust"]["build_status"], "running")
        text, _ = self.tool("agentic_run_status", {"run_id": "20000101-000000-nope"}, expect_error=True)
        self.assertIn("not found", text)

    def test_agentic_scores(self):
        text, data = self.tool("agentic_scores", {"run_id": RUN1})
        self.assertEqual(data["profile"], "agentic_fit")
        self.assertEqual([r["technology"] for r in data["leaderboard"]], ["go", "python"])
        self.assertEqual(data["matrix"]["go"]["functional_correctness"], 8.1)
        self.assertIn("Category matrix", text)
        _, data = self.tool("agentic_scores", {"run_id": RUN1, "profile": "cost_sensitive"})
        self.assertAlmostEqual(data["leaderboard"][0]["overall"], 7.1)
        self.tool("agentic_scores", {"run_id": RUN1, "profile": "nope"}, expect_error=True)
        text, _ = self.tool("agentic_scores", {"run_id": RUN_PARTIAL}, expect_error=True)
        self.assertIn("no scores", text)

    def test_agentic_scorecard(self):
        text, data = self.tool("agentic_scorecard", {"run_id": RUN1, "technology": "python"})
        self.assertEqual(data["issue_counts"], {"critical": 1, "major": 1, "minor": 1, "info": 0})
        self.assertEqual(data["strengths"], ["clear module split"])
        self.assertEqual(data["scores"]["functional_correctness"]["score"], 8.0)
        self.assertEqual([r["id"] for r in data["requirements_not_passing"]], ["FR-2"])
        self.assertEqual(data["harness_acceptance"]["total"], 40)
        self.assertLess(text.index("[critical]"), text.index("[major]"))
        self.assertLess(text.index("[major]"), text.index("[minor]"))
        text, _ = self.tool("agentic_scorecard", {"run_id": RUN1, "technology": "rust"}, expect_error=True)
        self.assertIn("no scorecard", text)

    def test_agentic_compare_runs(self):
        text, data = self.tool("agentic_compare_runs", {"run_ids": [RUN1, RUN2, RUN_PARTIAL]})
        self.assertEqual(data["overall_matrix"]["go"], {RUN1: 8.1, RUN2: 7.0, RUN_PARTIAL: None})
        self.assertEqual(data["runs"][0]["build_cost_usd"]["python"], 3.0)
        self.assertIn("Not scored yet", text)
        self.assertIn("opus/sonnet", text)
        _, data = self.tool("agentic_compare_runs", {"run_ids": [RUN1], "profile": "cost_sensitive"})
        self.assertAlmostEqual(data["overall_matrix"]["python"][RUN1], 6.5)

    def test_agentic_rubric(self):
        try:
            import tomllib  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("tomllib needs Python >= 3.11")
        text, data = self.tool("agentic_rubric")
        ids = [c["id"] for c in data["categories"]]
        self.assertIn("functional_correctness", ids)
        self.assertIn("token_cost", ids)
        self.assertEqual(data["default_profile"], "agentic_fit")
        self.assertIn("agentic_fit", data["profiles"])
        self.assertIn("`token_cost`", text)


class EmptyRepoTests(ServerTestBase):
    """A repo with nothing in it: every tool must answer cleanly."""
    make_repo = False

    def test_empty(self):
        res = result_of(self.server.call("list_suites"))
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["suites"], [])
        res = result_of(self.server.call("core_language_results"))
        self.assertFalse(res["isError"])
        self.assertFalse(res["structuredContent"]["available"])
        self.assertIn("No core_language results", res["content"][0]["text"])
        res = result_of(self.server.call("agentic_list_runs"))
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["runs"], [])
        res = result_of(self.server.call("agentic_scores", {"run_id": "x"}))
        self.assertTrue(res["isError"])
        res = result_of(self.server.call("agentic_rubric"))
        self.assertTrue(res["isError"])


if __name__ == "__main__":
    unittest.main()
