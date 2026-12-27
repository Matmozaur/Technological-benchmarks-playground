"""spread.py and `init --repeat`: median and range over repeated runs."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agentic_bench import spread
from agentic_bench.config import load_config


def metric(mid: str, better: str | None, values: dict, unit: str = "") -> dict:
    return {"id": mid, "name": mid, "group": "G", "unit": unit, "better": better, "values": values}


class SpreadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-spread-"))
        self.cfg = load_config(overrides=[f'paths.runs_dir="{self.tmp}"', f'paths.work_dir="{self.tmp / "w"}"'])

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_dir(self, rid: str, go: float, py: float, spec: str = "same", model: str = "sonnet", series: str | None = "s",
                harness: str = "h1") -> None:
        d = self.tmp / rid
        (d / "spec").mkdir(parents=True)
        (d / "spec" / "SPEC.md").write_text(spec)
        run = {"run_id": rid, "spec": {"name": "x"}, "technologies": [{"id": "go", "label": "Go"}, {"id": "py", "label": "Py"}],
               "build": {"model": model, "effort": "medium"}, "qa": {"model": "opus", "effort": "medium"}}
        (d / "run.json").write_text(json.dumps(run | ({"series": series} if series else {})))
        (d / "results.json").write_text(json.dumps({"metrics": [
            metric("cost", "lower", {"go": go, "py": py}, "$"), metric("ok", "higher", {"go": True, "py": go < 2}),
            metric("status", None, {"go": "succeeded", "py": "failed"})]}))
        for t in ("go", "py"):
            h = d / "qa" / t / "harness_results"
            h.mkdir(parents=True)
            (h / "summary.json").write_text(json.dumps({"harness_sha256": harness}))

    def test_series(self) -> None:
        for k, (go, py) in enumerate([(1.0, 3.0), (2.0, 2.5), (1.5, 4.0)], 1):
            self.run_dir(f"s-r{k}", go, py)
        out = spread.spread(self.cfg, ["s"])
        self.assertEqual((out["runs"], out["warnings"]), (["s-r1", "s-r2", "s-r3"], []))
        body = json.loads((self.tmp / "s" / "spread.json").read_text())
        cost, ok = body["metrics"]                   # the text metric is left out
        self.assertEqual({k: cost["values"]["go"][k] for k in ("n", "median", "min", "max")},
                         {"n": 3, "median": 1.5, "min": 1.0, "max": 2.0})
        self.assertEqual(cost["close"], ["go"])      # py's best (2.5) is worse than go's worst (2.0)
        self.assertEqual(ok["values"]["py"]["sum"], 2)
        md = (self.tmp / "s" / "spread.md").read_text()
        self.assertIn("| cost | **$1.50 ($1.00 to $2.00)** | $3.00 ($2.50 to $4.00) |", md)
        self.assertIn("| ok | 3/3 yes | 2/3 yes |", md)     # two of three is not told apart from three of three

    def test_overlap_is_not_separated(self) -> None:
        self.run_dir("s-r1", 1.0, 3.0)
        self.run_dir("s-r2", 3.5, 4.0)
        out = spread.spread(self.cfg, ["s"])
        self.assertEqual(out["not_separated_from_best"]["cost"], ["go", "py"])
        self.assertIn("only 2 runs", out["warnings"][0])

    def test_refuses_what_is_no_repeat(self) -> None:
        self.run_dir("a", 1, 2, series=None)
        self.run_dir("b", 1, 2, series=None, spec="other")
        self.run_dir("c", 1, 2, series=None, model="opus")
        self.run_dir("d", 1, 2, series=None, harness="h2")
        for args in (["a"], ["a", "b"], ["a", "c"]):
            with self.subTest(args=args), self.assertRaises(spread.SpreadError):
                spread.spread(self.cfg, args)
        self.assertIn("different harness versions", spread.spread(self.cfg, ["a", "d"])["warnings"][0])


if __name__ == "__main__":
    unittest.main()
