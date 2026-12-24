"""report.write_report() on the synthetic run of test_scoring (works without matplotlib)."""
from __future__ import annotations

import builtins
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agentic_bench import report, scoring, util  # noqa: E402
from test_scoring import make_synthetic_run  # noqa: E402

_real_import = builtins.__import__


def _no_matplotlib(name, *args, **kwargs):
    if name == "matplotlib" or name.startswith("matplotlib."):
        raise ImportError("matplotlib disabled for this test")
    return _real_import(name, *args, **kwargs)


class ReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-report-"))
        self.cfg, self.layout = make_synthetic_run(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self) -> str:
        with mock.patch.object(builtins, "__import__", _no_matplotlib):
            path = report.write_report(self.cfg, self.layout)
        self.assertEqual(path, self.layout.report_dir / "report.md")
        return path.read_text(encoding="utf-8")

    def test_report_without_matplotlib(self) -> None:
        scoring.score_run(self.cfg, self.layout, calibrated=True)
        md = self._write()
        rubric = scoring.load_rubric(self.cfg)
        for tech in ("alpha", "beta", "gamma"):
            self.assertIn(f"### {tech}", md)
        for c in rubric["categories"]:
            self.assertIn(c["name"], md)
        for section in ("## Run", "## Leaderboard", "## Category scores", "## Cost & efficiency",
                        "## Shared harness", "## Technologies", "## Calibration", "## Warnings",
                        "## Methodology"):
            self.assertIn(section, md)
        # metadata
        self.assertIn("opus", md)
        self.assertIn("sonnet", md)
        self.assertIn("4 requirements (2 MUST, 1 SHOULD, 1 MAY)", md)
        # leaderboard: default profile first, all profiles present
        self.assertIn("| Rank | Technology | p1 (default) | p2 |", md)
        # category matrix: n/a for null, calibration marker
        self.assertIn("n/a", md)
        self.assertIn("(+2.0 cal.)", md)
        # cost table and harness/perf tables
        self.assertIn("$2.00", md)
        self.assertIn("skill:notes", md)
        self.assertIn("throughput_lines_per_s", md)
        self.assertIn("lines/s", md)
        self.assertIn("**1000**", md)               # best throughput in bold
        self.assertIn("3/4", md)
        self.assertIn("FAILED (exit 1)", md)        # gamma clean build
        # per technology
        self.assertIn("alpha verdict.", md)
        self.assertIn("**critical** [robustness] alpha crash", md)
        self.assertLess(md.index("alpha crash"), md.index("alpha minor thing"))   # by severity
        self.assertIn("diff: 2 files, +30 −4", md)
        self.assertIn("[QA_REPORT.md](../qa/alpha/QA_REPORT.md)", md)
        self.assertIn("No QA scorecard", md)        # gamma
        self.assertIn("README.md missing", md)      # beta delivery problems
        # calibration and warnings
        self.assertIn("QA for beta was harsher than for alpha.", md)
        self.assertIn("too strict", md)
        self.assertIn("`t3`", md)
        self.assertIn("matplotlib is not installed", md)
        self.assertIn("gamma: no scorecard.json", md)
        # methodology / limitations
        self.assertIn("no variance estimate", md)
        self.assertNotIn("![", md)                  # no charts linked without matplotlib

        rj = util.read_json(self.layout.report_dir / "report.json")
        self.assertEqual(rj["scores"]["ranking"], ["alpha", "beta", "gamma"])
        self.assertEqual(rj["metrics"]["alpha"]["totals"]["total_cost_usd"], 2.0)
        self.assertEqual(rj["charts"], [])
        self.assertEqual(rj["run"]["qa_model"], "sonnet")

    def test_report_computes_scores_when_missing(self) -> None:
        self.assertFalse(self.layout.scores_json.exists())
        md = self._write()
        self.assertTrue(self.layout.scores_json.exists())
        self.assertIn("### alpha", md)

    def test_report_uncalibrated_single_tech(self) -> None:
        shutil.rmtree(self.layout.build_dir("beta"))
        shutil.rmtree(self.layout.build_dir("gamma"))
        self.layout.calibration_json().unlink()
        scoring.score_run(self.cfg, self.layout)
        md = self._write()
        self.assertIn("scores uncalibrated", md)
        self.assertIn("No calibration was applied (single technology).", md)
        self.assertIn("single technology", md)

    @unittest.skipUnless(__import__("importlib").util.find_spec("matplotlib"), "matplotlib not installed")
    def test_charts_with_matplotlib(self) -> None:
        scoring.score_run(self.cfg, self.layout)
        report.write_report(self.cfg, self.layout)
        for name in ("overall.png", "heatmap.png", "cost.png"):
            self.assertTrue((self.layout.report_dir / name).is_file(), name)
        md = (self.layout.report_dir / "report.md").read_text(encoding="utf-8")
        self.assertIn("![Overall score](overall.png)", md)


if __name__ == "__main__":
    unittest.main()
