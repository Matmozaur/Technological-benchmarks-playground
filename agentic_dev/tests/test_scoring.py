"""Scoring (scoring.py), scorecard validation (scorecard.py) and the report (report.py)."""
from __future__ import annotations

import copy
import unittest

from agentic_bench import report, scorecard, scoring

RUBRIC = scoring.load_rubric(path=scoring.resolve_path("rubric/rubric.toml"))
QA_CATS = ["correctness", "robustness", "performance", "design"]


def card(tech, score=7.0, issues=()):
    return {"technology": tech, "summary": f"{tech} verdict.",
            "scores": {c: {"score": score, "justification": "evidence"} for c in QA_CATS},
            "issues": list(issues)}


def harness(build_ok=True, passed=40, total=50):
    return {"build": {"ran": True, "exit_code": 0 if build_ok else 1, "timed_out": False},
            "acceptance": {"ran": build_ok, "passed": passed if build_ok else 0, "total": total if build_ok else 0}}


def perf(wall, rss):
    return {"metrics": [{"name": "wall_s", "value": wall, "better": "lower", "kind": "performance"},
                        {"name": "rss_mb", "value": rss, "better": "lower", "kind": "resource"}]}


def build(tokens, valid=True):
    return {"status": "succeeded" if valid else "failed", "delivery_valid": valid,
            "totals": {"total_tokens": tokens, "tool_calls": 10, "wall_clock_s": 600},
            "artifacts": {"loc_total": 100}}


class RubricTest(unittest.TestCase):
    def test_five_categories_weights_sum_to_100(self) -> None:
        ids = [c["id"] for c in RUBRIC["category"]]
        self.assertEqual(ids, ["correctness", "robustness", "performance", "design", "cost"])
        self.assertEqual(sum(c["weight"] for c in RUBRIC["category"]), 100)
        self.assertEqual(scorecard.qa_categories(RUBRIC), QA_CATS)


class RelativeTest(unittest.TestCase):
    def test_relative(self) -> None:
        self.assertEqual(scoring.relative(10, 10, "lower", 2.5), 10)
        self.assertAlmostEqual(scoring.relative(20, 10, "lower", 2.5), 7.5)
        self.assertAlmostEqual(scoring.relative(5, 10, "higher", 2.5), 7.5)
        self.assertEqual(scoring.relative(10 * 2 ** 5, 10, "lower", 2.5), 0)
        self.assertEqual(scoring.relative(0, 0, "lower", 2.5), 10)


class ComputeTest(unittest.TestCase):
    def data(self):
        return {
            "python": {"build": build(200_000), "harness": harness(True, 45, 50), "perf": perf(2.0, 50),
                       "scorecard": card("python", 6, [{"severity": "major", "category": "robustness",
                                                         "title": "t", "evidence": "e"}])},
            "go": {"build": build(100_000), "harness": harness(True, 50, 50), "perf": perf(1.0, 25),
                   "scorecard": card("go", 8)},
            "rust": {"build": build(50_000, valid=False), "harness": harness(False), "perf": None,
                     "scorecard": card("rust", 1)},
        }

    def test_blend_and_ranking(self) -> None:
        s = scoring.compute(RUBRIC, self.data())
        go, py, rust = (s["technologies"][t]["categories"] for t in ("go", "python", "rust"))
        self.assertAlmostEqual(go["correctness"]["score"], 0.7 * 10 + 0.3 * 8)
        self.assertEqual((go["correctness"]["measured"], go["correctness"]["qa"]), (10.0, 8.0))
        self.assertAlmostEqual(py["correctness"]["measured"], 9.0)
        self.assertEqual(go["performance"]["measured"], 10.0)
        self.assertAlmostEqual(py["performance"]["measured"], 7.5)      # 2x slower and 2x the memory
        self.assertEqual(rust["correctness"]["measured"], 0.0)          # clean rebuild failed
        self.assertEqual(rust["performance"]["measured"], 0.0)          # no metrics produced
        self.assertEqual(go["robustness"], {"score": 8.0, "measured": None, "qa": 8.0})
        # cost: the reference is the cheapest *working* build (go), the failed one is capped
        self.assertEqual(go["cost"]["score"], 10.0)
        self.assertAlmostEqual(py["cost"]["score"], 7.5)
        self.assertEqual(rust["cost"]["score"], 4.0)
        self.assertEqual([r["technology"] for r in s["ranking"]], ["go", "python", "rust"])
        self.assertEqual(s["technologies"]["python"]["facts"]["issues"], {"critical": 0, "major": 1, "minor": 0})
        self.assertEqual(s["warnings"], [])

    def test_missing_parts(self) -> None:
        d = self.data()
        d["python"]["scorecard"] = None          # QA failed: measured parts only
        d["go"]["harness"] = None                # QA not run: judged parts only, cost from delivery_valid
        d["go"]["perf"] = None
        s = scoring.compute(RUBRIC, d)
        py, go = s["technologies"]["python"]["categories"], s["technologies"]["go"]["categories"]
        self.assertAlmostEqual(py["correctness"]["score"], 9.0)
        self.assertIsNone(py["robustness"]["score"])
        self.assertEqual(go["correctness"]["score"], 8.0)
        self.assertIn("python: no score for robustness", s["warnings"])
        self.assertIsNotNone(s["technologies"]["python"]["overall"])

    def test_no_tokens_and_null_overall_last(self) -> None:
        d = {"a": {"build": {}, "harness": None, "perf": None, "scorecard": None},
             "b": {"build": build(10), "harness": harness(), "perf": None, "scorecard": card("b")}}
        s = scoring.compute(RUBRIC, d)
        self.assertIsNone(s["technologies"]["a"]["overall"])
        self.assertEqual([r["technology"] for r in s["ranking"]], ["b", "a"])

    def test_report_renders(self) -> None:
        d = self.data()
        s = scoring.compute(RUBRIC, d)
        run = {"run_id": "r1", "spec": {"name": "log-analyzer"}, "build": {"model": "opus"}, "qa": {"model": "sonnet"},
               "technologies": [{"id": "go", "label": "Go 1.27"}, {"id": "python", "label": "Python"}, {"id": "rust"}]}
        md = report.render(run, s, {t: d[t]["scorecard"] for t in d} | {"rust": None})
        self.assertIn("# log-analyzer: r1", md)
        self.assertIn("| 1 | Go 1.27 |", md)
        self.assertIn("50/50", md)
        self.assertIn("`wall_s`", md)
        self.assertIn("_No scorecard._", md)
        self.assertIn("**major** (robustness): t", md)


class ScorecardTest(unittest.TestCase):
    def test_valid(self) -> None:
        self.assertEqual(scorecard.validate(card("go"), "go", RUBRIC), [])
        self.assertEqual(scorecard.validate(card("go", 0), "go", RUBRIC), [])
        self.assertEqual(scorecard.validate(card("go", 10), "go", RUBRIC), [])

    def test_each_rule(self) -> None:
        def broken(fn):
            c = copy.deepcopy(card("go", issues=[{"severity": "minor", "category": "design", "title": "t", "evidence": "e"}]))
            fn(c)
            return scorecard.validate(c, "go", RUBRIC)
        cases = {
            "technology": lambda c: c.update(technology="rust"),
            "scores.design is missing": lambda c: c["scores"].pop("design"),
            "scores.cost is not a QA category": lambda c: c["scores"].update(cost={"score": 1, "justification": "x"}),
            "from 0 to 10": lambda c: c["scores"]["robustness"].update(score=11),
            "justification": lambda c: c["scores"]["robustness"].update(justification=" "),
            "severity": lambda c: c["issues"][0].update(severity="info"),
            "issues[0].category": lambda c: c["issues"][0].update(category="cost"),
            "issues[0].evidence": lambda c: c["issues"][0].pop("evidence"),
            '"issues" must be a list': lambda c: c.update(issues={}),
            '"summary"': lambda c: c.pop("summary"),
        }
        for needle, fn in cases.items():
            with self.subTest(needle):
                errors = broken(fn)
                self.assertTrue(any(needle in e for e in errors), errors)
        self.assertEqual(scorecard.validate([], "go", RUBRIC), ["the scorecard must be a JSON object"])
        self.assertTrue(scorecard.validate({**card("go"), "scores": {**card("go")["scores"],
                                            "design": {"score": True, "justification": "x"}}}, "go", RUBRIC))


if __name__ == "__main__":
    unittest.main()
