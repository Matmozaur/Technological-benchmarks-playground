"""usage.py: tokens and cost from (made-up) Claude Code transcripts, and util.count_loc."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentic_bench import usage, util
from agentic_bench.config import load_config

PRICES = {"m": {"input": 1, "cache_write": 2, "cache_write_1h": 4, "cache_read": 0.1, "output": 10},
          "h": {"input": 1, "cache_write": 2, "cache_write_1h": 4, "cache_read": 0.1, "output": 10,
                "long_prompt_over": 1000,
                "long_prompt": {"input": 5, "cache_write": 5, "cache_write_1h": 5, "cache_read": 5, "output": 50}}}


def request(mid, model="m", inp=0, write=0, read=0, out=0, hour=0, tool_use=None):
    content = [{"type": "tool_use", "id": tool_use, "name": "Agent"}] if tool_use else [{"type": "text", "text": "x"}]
    return {"type": "assistant", "message": {"id": mid, "model": model, "content": content, "usage": {
        "input_tokens": inp, "cache_creation_input_tokens": write, "cache_read_input_tokens": read,
        "output_tokens": out, "cache_creation": {"ephemeral_1h_input_tokens": hour}}}}


class UsageTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = {"paths": {"transcripts_dir": str(self.root)}, "prices": PRICES}

    def transcript(self, agent, entries, *, session="s1", tech="go", start="2026-01-01T00:00:00Z", prompt=None, **meta):
        d = self.root / "project" / session / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        prompt = prompt or f"WORKSPACE: /repo/agentic_dev/work/r1/builds/{tech}/workspace\nBRIEF: /x"
        head = [{"type": "attachment"}, {"type": "user", "timestamp": start, "message": {"content": prompt}}]
        (d / f"agent-{agent}.jsonl").write_text("\n".join(json.dumps(e) for e in head + entries) + '\n{"cut off')
        (d / f"agent-{agent}.meta.json").write_text(json.dumps({"agentType": "bench-builder", **meta}))

    def test_sums_every_request_once(self) -> None:
        two = request("b", read=1000, out=20)
        self.transcript("1", [request("a", inp=10, write=1000, out=10, hour=400), two, two,
                              request("z", model="<synthetic>", out=999)])
        u = usage.measure(self.cfg, "r1", "go")
        self.assertEqual({k: u[k] for k in ("requests", "input", "cache_write", "cache_read", "output", "total")},
                         {"requests": 2, "input": 10, "cache_write": 1000, "cache_read": 1000, "output": 30, "total": 2040})
        self.assertAlmostEqual(u["cost_usd"], round((10 + 600 * 2 + 400 * 4 + 100 + 300) / 1e6, 4))

    def test_only_the_builder_of_that_run_and_technology(self) -> None:
        self.transcript("1", [request("a", out=1)], tech="rust")
        self.transcript("2", [request("b", out=1)], agentType="bench-qa-evaluator")
        self.assertIsNone(usage.measure(self.cfg, "r1", "go"))
        self.assertIsNone(usage.measure(self.cfg, "r2", "rust"))
        self.assertEqual(usage.measure(self.cfg, "r1", "rust")["total"], 1)

    def test_copies_of_a_resumed_session_and_restarts(self) -> None:
        self.transcript("1", [request("a", out=1)], session="copy")
        self.transcript("1", [request("a", out=1), request("b", out=2)])
        self.assertEqual(usage.measure(self.cfg, "r1", "go")["total"], 3)
        self.transcript("2", [request("c", out=50)], start="2026-01-02T00:00:00Z")
        self.assertEqual(usage.measure(self.cfg, "r1", "go")["total"], 50)

    def test_helper_subagents_count(self) -> None:
        self.transcript("1", [request("a", out=1, tool_use="t1")])
        self.transcript("2", [request("b", out=10, tool_use="t2")], prompt="help", agentType="Explore", toolUseId="t1")
        self.transcript("3", [request("c", out=100)], prompt="help", agentType="Explore", toolUseId="t2")
        self.transcript("4", [request("d", out=1000)], prompt="other", agentType="Explore", toolUseId="t9")
        u = usage.measure(self.cfg, "r1", "go")
        self.assertEqual((u["total"], u["helpers"], u["requests"]), (111, 2, 3))

    def test_prices(self) -> None:
        self.transcript("1", [request("a", model="h-20260101", inp=1000), request("b", model="h", inp=1001)])
        self.assertEqual(usage.measure(self.cfg, "r1", "go")["cost_usd"], round((1000 + 5005) / 1e6, 4))
        self.transcript("2", [request("a", inp=5), request("b", model="unpriced", inp=5)], tech="c")
        u = usage.measure(self.cfg, "r1", "c")
        self.assertEqual((u["total"], u["cost_usd"]), (10, None))
        for model, p in load_config()["prices"].items():
            for table in (p, p.get("long_prompt", p)):
                self.assertLessEqual({"input", "cache_write", "cache_write_1h", "cache_read", "output"}, set(table), model)


class LocTest(unittest.TestCase):
    def test_installed_dependencies_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for rel in ("src/app.php", "tests/app_test.php", "vendor/lib/a.php", "deps/b.php"):
                (ws / rel).parent.mkdir(parents=True, exist_ok=True)
                (ws / rel).write_text("<?php\n\necho 1;\n")
            self.assertEqual(util.count_loc(ws)["loc_total"], 6)        # no git: only vendor/ is known
            (ws / ".gitignore").write_text("deps/\n")
            util.git_init_baseline(ws)
            loc = util.count_loc(ws)
            self.assertEqual((loc["loc_total"], loc["files"], loc["test_files"]), (4, 2, 1))


if __name__ == "__main__":
    unittest.main()
