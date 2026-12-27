"""compare.py (results.json), charts.py, report.py and scorecard.py: every metric
compared on its own, plus the weighted QA score; no overall ranking."""
from __future__ import annotations

import copy
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from agentic_bench import charts, compare, report, scorecard, util
from agentic_bench.config import load_config
from agentic_bench.layout import RunLayout

RUBRIC = compare.load_rubric(path=compare.resolve_path("rubric/rubric.toml"))
QA_CATS = ["correctness", "robustness", "performance", "design"]


def card(tech, score=7.0, issues=()):
    return {"technology": tech, "summary": f"{tech} verdict.",
            "scores": {c: {"score": score, "justification": "evidence"} for c in QA_CATS},
            "issues": list(issues)}


def harness(build_ok=True, passed=40, total=50, size_mb=None):
    return {"build": {"ran": True, "exit_code": 0 if build_ok else 1, "timed_out": False},
            **({"program_size": {"mb": size_mb}} if size_mb is not None else {}),
            "tests": {"ran": build_ok, "exit_code": 0 if build_ok else None, "timed_out": False},
            "acceptance": {"ran": build_ok, "passed": passed if build_ok else 0, "total": total if build_ok else 0}}


def acceptance(results: dict[str, list[str]]):
    """{tag: [status, ...]} -> acceptance.json"""
    tests = [{"id": f"{tag}.{i}", "tags": [tag], "status": st} for tag, sts in results.items() for i, st in enumerate(sts)]
    return {"total": len(tests), "passed": sum(t["status"] == "passed" for t in tests), "tests": tests}


def perf(wall, rss):
    return {"metrics": [{"name": "wall_s", "value": wall, "unit": "s", "better": "lower", "kind": "performance"},
                        {"name": "rss_mb", "value": rss, "unit": "MB", "better": "lower", "kind": "resource"}]}


def build(tokens, valid=True):
    return {"status": "succeeded" if valid else "failed", "delivery_valid": valid,
            "totals": {"context_tokens": 1, "tool_calls": 10, "wall_clock_s": 600},
            "usage": {"total": tokens, "output": 10_000, "cost_usd": tokens / 100_000},
            "artifacts": {"loc_total": 100}, "extensions": {"skills": ["x"], "agents": []}}


def data():
    return {
        "python": {"build": build(200_000), "harness": harness(True, 45, 50, 40.0), "perf": perf(2.0, 50),
                   "acceptance": acceptance({"functional": ["passed"] * 3, "invalid_input": ["passed", "failed"]}),
                   "scorecard": card("python", 6, [{"severity": "major", "category": "robustness", "title": "t", "evidence": "e"}])},
        "go": {"build": build(100_000), "harness": harness(True, 50, 50, 10.0), "perf": perf(1.0, 25),
               "acceptance": acceptance({"functional": ["passed"] * 3, "invalid_input": ["passed", "passed"]}),
               "scorecard": card("go", 8)},
        "rust": {"build": build(50_000, valid=False), "harness": harness(False), "perf": None, "acceptance": None,
                 "scorecard": card("rust", 1)},
    }


def by_id(results):
    return {m["id"]: m for m in results["metrics"]}


class RubricTest(unittest.TestCase):
    def test_qa_score_components_and_weights(self) -> None:
        self.assertEqual(scorecard.qa_categories(RUBRIC), QA_CATS)
        w = compare.qa_weights(RUBRIC)
        self.assertEqual(w, {"correctness": 0.40, "robustness": 0.25, "design": 0.20, "issues": 0.15})
        self.assertAlmostEqual(sum(w.values()), 1.0)
        self.assertEqual(compare.issue_penalties(RUBRIC), {"critical": 2.5, "major": 0.5, "minor": 0.1})


class CompareTest(unittest.TestCase):
    def test_qa_score_is_the_weighted_mean(self) -> None:
        c = card("go", issues=[{"severity": "critical"}, {"severity": "minor"}])
        for cid, v in {"correctness": 10, "robustness": 6, "performance": 0, "design": 5}.items():
            c["scores"][cid]["score"] = v
        self.assertEqual(compare.issues_score(RUBRIC, c), 7.4)       # 10 - 2.5 - 0.1
        # performance (evaluator's or measured) is not part of the QA score
        self.assertEqual(compare.qa_score(RUBRIC, c), round(4.0 + 1.5 + 1.0 + 1.11, 2))
        # the lag penalty comes off robustness: 6 - 0.5
        self.assertEqual(compare.qa_score(RUBRIC, c, lag=0.5), round(4.0 + 1.375 + 1.0 + 1.11, 2))
        self.assertEqual(compare.issues_score(RUBRIC, card("go", issues=[{"severity": "critical"}] * 5)), 0.0)
        self.assertIsNone(compare.qa_score(RUBRIC, None))
        m = by_id(compare.compute(RUBRIC, data()))
        self.assertNotIn("perf_score", m)                              # no performance composite
        self.assertEqual(m["issues_score"]["values"], {"python": 9.5, "go": 10.0, "rust": 10.0})
        self.assertEqual(m["qa_score"]["values"], {"python": 6.53, "go": 8.3, "rust": 2.35})
        self.assertEqual((m["qa_score"]["group"], m["qa_score"]["better"], m["qa_score"]["best"]),
                         ("QA evaluation", "higher", ["go"]))
        self.assertIn("correctness 40%", m["qa_score"]["description"])
        self.assertIn("performance is not included", m["qa_score"]["description"])

    def test_lag_penalty_only_beyond_threshold_on_serving_metrics(self) -> None:
        ms = [compare.metric("perf_mixed_rps", "rps", "Performance", {"a": 1000.0, "b": 200.0, "c": 10.0, "d": 1.0},
                             better="higher", ratio=True),
              compare.metric("perf_startup_s", "s", "Performance", {"a": 1.0, "b": 50.0, "c": 1.0, "d": 1.0},
                             better="lower", ratio=True)]
        lag = compare.lag_penalties(RUBRIC, ms, ["a", "b", "c", "d", "e"])
        self.assertEqual(lag["a"], 0.0)
        self.assertEqual(lag["b"], 0.0)          # 5x slower and slow start-up: not lag
        self.assertEqual(lag["c"], 1.0)          # 100x worse: log10(100 / 10) = 1
        self.assertEqual(lag["d"], 1.0)          # capped at max
        self.assertIsNone(lag["e"])

    def test_bar_list_best_first_with_ties_and_missing(self) -> None:
        labels = {"a": "Alpha 1.2", "b": "Beta (x)", "c": "Gamma", "d": "Delta"}
        lat = compare.metric("perf_p99_ms", "p99", "Performance", {"a": 20.0, "b": 10.0, "c": 10.0, "d": None},
                             unit="ms", better="lower", ratio=True)
        html = report.bar_list(lat, ["a", "b", "c", "d"], labels)
        self.assertLess(html.index(">Beta<"), html.index(">Gamma<"))
        self.assertLess(html.index(">Gamma<"), html.index(">Alpha<"))         # version dropped from the name
        self.assertLess(html.index(">Alpha<"), html.index(">Delta<"))         # not measured goes last
        self.assertEqual(html.count('<span class="pos">1</span>'), 2)         # tie shares position 1
        self.assertIn('style="width:50.0%"', html)                             # 2x worse -> half the best bar
        self.assertIn("×2.00", html)
        self.assertIn("not measured", html)
        qa = compare.metric("qa_score", "QA", "QA evaluation", {"a": 8.0, "b": 9.0}, unit="/10", better="higher",
                            scale_max=10)
        html = report.bar_list(qa, ["a", "b"], labels)
        self.assertIn('style="width:90.0%"', html)
        self.assertIn("1 pt behind", html)

    def test_no_overall_score_or_ranking(self) -> None:
        r = compare.compute(RUBRIC, data())
        self.assertFalse({"ranking", "overall", "weights"} & set(r))
        self.assertEqual(r["technologies"], ["python", "go", "rust"])
        self.assertEqual(r["warnings"], [])

    def test_metric_values_best_and_ratio(self) -> None:
        m = by_id(compare.compute(RUBRIC, data()))
        acc = m["acceptance_pass_rate"]
        self.assertEqual(acc["values"], {"python": 90.0, "go": 100.0, "rust": 0.0})   # failed rebuild = 0 of 50
        self.assertEqual(acc["detail"], {"python": "45/50", "go": "50/50", "rust": "0/50"})
        self.assertEqual(acc["best"], ["go"])
        self.assertEqual(m["clean_rebuild"]["values"], {"python": True, "go": True, "rust": False})
        self.assertEqual(m["clean_rebuild"]["best"], ["python", "go"])
        self.assertEqual(m["tokens"]["best"], ["rust"])                               # raw value, no capping
        self.assertEqual(m["tokens"]["ratio"], {"python": 4.0, "go": 2.0, "rust": 1.0})
        self.assertEqual(m["cost_usd"]["values"], {"python": 2.0, "go": 1.0, "rust": 0.5})
        self.assertEqual(m["perf_wall_s"]["ratio"], {"python": 2.0, "go": 1.0})
        self.assertIsNone(m["perf_wall_s"]["values"]["rust"])
        self.assertEqual(m["qa_correctness"]["values"], {"python": 6.0, "go": 8.0, "rust": 1.0})
        self.assertEqual(m["issues_major"]["values"], {"python": 1, "go": 0, "rust": 0})
        self.assertEqual(m["issues_major"]["best"], ["go", "rust"])
        self.assertEqual(m["acceptance_tag_invalid_input"]["values"], {"python": 50.0, "go": 100.0, "rust": 0.0})
        self.assertEqual(m["loc"]["best"], [])                                         # shown, not compared
        self.assertEqual(m["build_status"]["values"]["rust"], "failed")

    def test_missing_parts_give_none_and_warnings(self) -> None:
        d = data()
        d["python"]["scorecard"] = None
        d["go"]["harness"] = None
        r = compare.compute(RUBRIC, d)
        m = by_id(r)
        self.assertIsNone(m["qa_design"]["values"]["python"])
        self.assertIsNone(m["acceptance_pass_rate"]["values"]["go"])
        self.assertIn("python: no valid QA scorecard, so the QA evaluation metrics are missing", r["warnings"])
        self.assertIn("go: QA was not prepared (no clean rebuild or shared tests)", r["warnings"])

    def test_unmeasured_usage_is_empty_never_the_context_size(self) -> None:
        d = data()
        d["go"]["build"]["usage"] = None
        d["rust"]["build"]["usage"]["cost_usd"] = None
        r = compare.compute(RUBRIC, d)
        m = by_id(r)
        self.assertEqual(m["tokens"]["values"], {"python": 200_000, "go": None, "rust": 50_000})
        self.assertEqual(m["cost_usd"]["values"], {"python": 2.0, "go": None, "rust": None})
        self.assertEqual(len(r["warnings"]), 2)


class ChartsTest(unittest.TestCase):
    def test_only_the_qa_score_scatters_zoomed_and_labeled(self) -> None:
        r = compare.compute(RUBRIC, data())
        run = {"run_id": "r1", "spec": {"name": "log-analyzer"},
               "technologies": [{"id": "python", "label": "Python 3.12"}, {"id": "go", "label": "Go"}, {"id": "rust"}]}
        svgs = report.build_charts(r, run)
        self.assertEqual(set(svgs), {"cost_vs_qa", "time_vs_qa"})
        self.assertIn("Builder time", svgs["time_vs_qa"])
        self.assertIn("QA score (weighted)", svgs["cost_vs_qa"])
        for name, svg in svgs.items():
            with self.subTest(name):
                root = ET.fromstring(svg)
                self.assertTrue(root.tag.endswith("svg"))
                self.assertIn("prefers-color-scheme:dark", svg)
                self.assertIn("<title>", svg)                 # hover tooltip on every mark
                self.assertIn('class="l lb c1"', svg)         # python's label in python's color
                self.assertIn('class="c2 ring"', svg)         # go's dot in go's color

    def test_nice_range_zooms(self) -> None:
        self.assertEqual(charts.nice_range(8.32, 9.4, floor=0, ceil=10), [8.0, 8.5, 9.0, 9.5, 10.0])
        self.assertEqual(charts.nice_range(0.2, 0.9, floor=0)[0], 0.0)

    def test_fmt_and_ticks(self) -> None:
        self.assertEqual(charts.fmt(412_000, "tokens"), "412K")
        self.assertEqual(charts.fmt(1_250_000, "tokens"), "1.2M")
        self.assertEqual(charts.fmt(98.5, "%"), "98.5%")
        self.assertEqual(charts.fmt(0.84, "s"), "0.84 s")
        self.assertEqual(charts.fmt(1.0, "x"), "1.00×")
        self.assertEqual(charts.fmt(None), "–")
        self.assertEqual(charts.nice_ticks(724_500), [0, 200_000, 400_000, 600_000, 800_000])
        self.assertEqual(charts.color_class(0), "c1")
        self.assertEqual(charts.color_class(8), "cn")     # never cycled

    def test_report_files(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="abench-report-"))
        try:
            cfg = load_config(overrides=[f'paths.runs_dir="{tmp}"'])
            layout = RunLayout(cfg, "r1")
            layout.root.mkdir(parents=True)
            layout.spec_dir.mkdir()
            (layout.spec_dir / "SPEC.md").write_text("# log-analyzer — access-log summary tool\n\nReads access\n"
                                                     "logs.\n\nSecond paragraph.\n\n## Interface\n\n- **kind**: `cli`\n")
            util.write_json(layout.run_json, {"run_id": "r1", "spec": {"name": "log-analyzer", "requirements": [
                                                  {"id": "FR-1", "priority": "MUST", "text": "count lines"}]},
                                              "build": {"model": "opus"}, "qa": {"model": "sonnet"},
                                              "technologies": [{"id": "python", "label": "Python 3.12"},
                                                               {"id": "go", "label": "Go"}, {"id": "rust"}]})
            d = data()
            r = compare.compute(RUBRIC, d)
            files = report.write(layout, r, {t: d[t]["scorecard"] for t in d}, RUBRIC)
            self.assertEqual(set(files), {"cost_vs_qa", "time_vs_qa"})
            md = layout.report_md.read_text()
            self.assertNotIn("**", md.split("## All other metrics")[1].split("## What")[0])     # no bold in rankings
            self.assertIn("| Shared acceptance tests passed | ↑ higher | Go: 100% (50/50) | Python 3.12: 90% (45/50) "
                          "| rust: 0% (0/50) |", md)
            self.assertIn("| Builder cost | ↓ lower | rust: $0.50 | Go: $1.00 ×2 | Python 3.12: $2.00 ×4 |", md)
            self.assertIn("| QA score (weighted) | ↑ higher | Go: 8.3 | Python 3.12: 6.53 | rust: 2.35 |", md)
            self.assertNotIn("Overall", md)
            self.assertNotIn("QA findings", md)
            self.assertNotIn("**major** (robustness): t", md)
            self.assertIn("## Task\n\n**log-analyzer — access-log summary tool**\n\nReads access logs.\n", md)
            self.assertNotIn("Interface", md)
            self.assertIn("### How the QA score is computed", md)
            self.assertIn("| Robustness | 25% | QA evaluator, 0-10, minus the lag penalty (below) |", md)
            self.assertIn("**Lag penalty**", md)
            self.assertIn("## Performance\n", md)
            self.assertNotIn("wall_s", md.split("## All other metrics")[1])     # perf only in its own section
            self.assertIn("critical −2.5, major −0.5, minor −0.1", md)
            self.assertIn("| wall_s | ↓ lower |", md.split("## Performance")[1])     # ranked in its own section
            self.assertNotIn("Performance score", md)
            q = md.split("## QA score\n")[1]
            self.assertLess(q.index("| Go |"), q.index("| Python 3.12 |"))             # best QA score first
            self.assertIn("![QA score against builder time](charts/time_vs_qa.svg)", md)
            self.assertIn("| Technology | QA score (weighted) | Shared acceptance tests passed | Builder cost | "
                          "Builder time |", md)
            html = layout.report_html.read_text()
            self.assertIn("<svg", html)
            self.assertIn("<p>Second paragraph.</p>", html)
            self.assertIn("<details><summary>All 1 requirements</summary><ul><li><b>FR-1</b> (MUST) count lines</li>", html)
            self.assertIn('<h2 id="cost_vs_qa">QA score against builder cost</h2>', html)
            self.assertNotIn('class="best"', html)
            self.assertNotIn("findings", html)
            self.assertIn("## What the metrics mean", md)
            self.assertIn("- **Builder tokens**: input, cached and output tokens", md)
            self.assertIn('<span class="desc">non-blank lines of source', html)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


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
            "one decimal": lambda c: c["scores"]["robustness"].update(score=8.25),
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


if __name__ == "__main__":
    unittest.main()
