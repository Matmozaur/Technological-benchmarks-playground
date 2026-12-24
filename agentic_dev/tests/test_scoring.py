"""scoring.py (ARCHITECTURE.md §9) on a hand-written synthetic run with three
technologies: alpha (good), beta (mediocre, delivery problems), gamma (failed build,
no scorecard). Expected values are computed by hand in the comments.
"""
from __future__ import annotations

import math
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic_bench import scoring, util  # noqa: E402
from agentic_bench.config import load_config  # noqa: E402
from agentic_bench.layout import RunLayout  # noqa: E402

TEST_RUBRIC = """
version = "test-1"
default_profile = "p1"

[objective]
points_per_doubling = 2.5
failed_build_cap = 4.0
calibration_max_delta = 2.0
requirement_priority_weights = { MUST = 3, SHOULD = 2, MAY = 1 }
requirement_status_values = { pass = 1.0, partial = 0.5, fail = 0.0, not_implemented = 0.0 }
token_weights = { input = 1.0, output = 5.0, cache_creation = 1.25, cache_read = 0.1 }

[[category]]
id = "requirements_completeness"
name = "Requirements completeness"
source = "blend"
objective_weight = 0.5
summary = "reqs"

[[category]]
id = "functional_correctness"
name = "Functional correctness"
source = "blend"
objective_weight = 0.6
summary = "acceptance"

[[category]]
id = "robustness"
name = "Robustness & error handling"
source = "qa"
summary = "weird input"

[[category]]
id = "performance"
name = "Performance & scalability"
source = "blend"
objective_weight = 0.6
summary = "speed"

[[category]]
id = "resource_efficiency"
name = "Resource efficiency"
source = "blend"
objective_weight = 0.5
summary = "memory"

[[category]]
id = "operability"
name = "Build, docs & operability"
source = "blend"
objective_weight = 0.4
summary = "ops"

[[category]]
id = "token_cost"
name = "Token cost"
source = "objective"
summary = "cost"

[[category]]
id = "agent_efficiency"
name = "Agentic development efficiency"
source = "objective"
summary = "efficiency"

[profiles.p1]
requirements_completeness = 1
functional_correctness = 1
robustness = 1
performance = 1
resource_efficiency = 1
operability = 1
token_cost = 1
agent_efficiency = 1

[profiles.p2]
robustness = 1
token_cost = 1
"""

REQUIREMENTS = [
    {"id": "FR-1", "priority": "MUST", "text": "a"},
    {"id": "FR-2", "priority": "MUST", "text": "b"},
    {"id": "FR-3", "priority": "SHOULD", "text": "c"},
    {"id": "NFR-1", "priority": "MAY", "text": "d"},
]
QA_CATS = ["requirements_completeness", "functional_correctness", "robustness", "performance",
           "resource_efficiency", "operability"]


def make_cfg(tmp: Path) -> dict:
    rubric = tmp / "rubric.toml"
    if not rubric.exists():
        rubric.write_text(TEST_RUBRIC, encoding="utf-8")
    return load_config(overrides=[
        f'paths.runs_dir="{tmp / "runs"}"',
        f'paths.local_workdir_root="{tmp / "work"}"',
        f'scoring.rubric="{rubric}"',
    ])


def _build(tech, status, cost, wall, turns, results, errors, valid=True, problems=()):
    return {
        "schema_version": "1.0", "technology": tech, "status": status,
        "delivery_valid": valid, "delivery_problems": list(problems),
        "workspace": f"/nonexistent/{tech}", "model": "opus", "sandbox": "docker",
        "started_at": "2026-12-24T10:00:00+00:00", "finished_at": "2026-12-24T11:00:00+00:00",
        "phases": [],
        "totals": {"wall_clock_s": wall, "duration_api_ms": 0, "num_turns": turns,
                   "total_cost_usd": cost, "input_tokens": 1000, "output_tokens": 500,
                   "cache_creation_input_tokens": 200, "cache_read_input_tokens": 5000,
                   "tool_calls": results, "tool_errors": errors, "tool_results": results},
        "artifacts": {"files": 4, "loc_total": 321, "loc_by_ext": {".py": 321}, "test_files": 1},
        "extensions": {"skills_added": ["notes"] if tech == "alpha" else [], "agents_added": [],
                       "mcp_servers": [], "plugins_enabled": []},
    }


def _summary(build_exit, acc=None):
    step = {"ran": True, "exit_code": build_exit, "duration_s": 3.0, "timed_out": False}
    acc = acc or {}
    return {"setup": {"ran": False, "exit_code": None, "duration_s": 0, "timed_out": False},
            "build": step, "builder_tests": dict(step),
            "acceptance": {"ran": build_exit == 0, "exit_code": 0, "duration_s": 1.0, "timed_out": False,
                           **acc},
            "perf": {"ran": build_exit == 0, "exit_code": 0, "duration_s": 1.0, "timed_out": False,
                     "metrics": 2}}


def _acceptance(statuses: dict[str, str]):
    tests = [{"id": tid, "requirements": ["FR-1"], "tags": ["functional"], "status": st,
              "duration_s": 0.1, "message": ""} for tid, st in statuses.items()]
    count = lambda s: sum(1 for t in tests if t["status"] == s)  # noqa: E731
    return {"schema_version": "1.0", "total": len(tests), "passed": count("passed"),
            "failed": count("failed"), "errored": count("errored"), "skipped": count("skipped"),
            "duration_s": 0.4, "tests": tests}


def _perf(throughput, rss):
    return {"schema_version": "1.0", "metrics": [
        {"name": "throughput_lines_per_s", "value": throughput, "unit": "lines/s", "better": "higher",
         "kind": "performance", "description": "t"},
        {"name": "peak_rss_mb", "value": rss, "unit": "MB", "better": "lower", "kind": "resource",
         "description": "m"},
    ], "notes": ""}


def _card(tech, statuses, score, disputes=()):
    return {
        "schema_version": "1.0", "technology": tech, "summary": f"{tech} verdict.",
        "requirements": [{"id": r, "status": s, "evidence": "e"} for r, s in statuses.items()],
        "tests_performed": [{"name": "empty input", "kind": "invalid_input", "result": "pass"}],
        "issues": [
            {"severity": "minor", "category": "robustness", "title": f"{tech} minor thing", "details": "d"},
            {"severity": "critical", "category": "robustness", "title": f"{tech} crash", "details": "boom"},
        ],
        "harness_disputes": [{"test_id": t, "reason": "harness bug"} for t in disputes],
        "extensibility_probe": {"attempted": True, "succeeded": True, "summary": "added --exclude",
                                "difficulty": "easy"},
        "scores": {c: {"score": score, "confidence": "high", "justification": "j", "evidence": []}
                   for c in QA_CATS},
        "strengths": [f"{tech} strength"], "weaknesses": [f"{tech} weakness"],
    }


def make_synthetic_run(tmp: Path, *, with_calibration: bool = True) -> tuple[dict, RunLayout]:
    cfg = make_cfg(tmp)
    layout = RunLayout(cfg, "synthetic")
    layout.root.mkdir(parents=True, exist_ok=True)
    util.write_json(layout.run_json, {
        "schema_version": "1.0", "run_id": "synthetic", "created_at": "2026-12-24T10:00:00+00:00",
        "spec": {"name": "toy", "source": "/x", "requirements": REQUIREMENTS},
        "technologies": [{"id": t, "label": t.title(), "has_profile": False}
                         for t in ("alpha", "beta", "gamma")],
        "build": {"model": "opus", "sandbox": "docker", "status": {}},
        "qa": {"model": "sonnet", "sandbox": "docker", "status": {}},
    })
    # alpha: good. beta: mediocre + delivery problems. gamma: failed build, no scorecard.
    util.write_json(layout.build_json("alpha"), _build("alpha", "succeeded", 2.0, 1000, 50, 100, 5))
    util.write_json(layout.build_json("beta"), _build("beta", "succeeded", 4.0, 2000, 100, 100, 10,
                                                      valid=False, problems=["README.md missing"]))
    util.write_json(layout.build_json("gamma"), _build("gamma", "failed", 1.0, 500, 20, 10, 0))

    hr = layout.harness_results
    util.write_json(hr("alpha") / "summary.json", _summary(0, {"total": 4, "passed": 3}))
    util.write_json(hr("alpha") / "acceptance.json",
                    _acceptance({"t1": "passed", "t2": "passed", "t3": "failed", "t4": "passed"}))
    util.write_json(hr("alpha") / "perf.json", _perf(1000, 50))
    util.write_json(hr("beta") / "summary.json", _summary(0, {"total": 4, "passed": 2}))
    util.write_json(hr("beta") / "acceptance.json",
                    _acceptance({"t1": "passed", "t2": "failed", "t3": "passed", "t4": "skipped"}))
    util.write_json(hr("beta") / "perf.json", _perf(500, 200))
    util.write_json(hr("gamma") / "summary.json", _summary(1))
    util.write_json(hr("gamma") / "acceptance.json",
                    {"schema_version": "1.0", "total": 0, "passed": 0, "failed": 0, "errored": 0,
                     "skipped": 0, "duration_s": 0, "tests": [], "error": "build failed"})
    util.write_json(hr("gamma") / "perf.json", {"schema_version": "1.0", "metrics": [], "error": "build failed"})

    all_pass = {r["id"]: "pass" for r in REQUIREMENTS}
    util.write_json(layout.scorecard("alpha"), _card("alpha", all_pass, 8.0))
    util.write_json(layout.scorecard("beta"), _card(
        "beta", {"FR-1": "pass", "FR-2": "partial", "FR-3": "fail", "NFR-1": "untestable"}, 6.0,
        disputes=["t2"]))
    layout.qa_report("alpha").write_text("# QA report alpha\n", encoding="utf-8")
    util.write_json(layout.qa_tech_out("alpha") / "probe_diff.json",
                    {"shortstat": "2 files changed", "files_changed": 2, "insertions": 30,
                     "deletions": 4, "files": ["a", "b"]})
    if with_calibration:
        util.write_json(layout.calibration_json(), {
            "schema_version": "1.0",
            "adjustments": [
                {"technology": "beta", "category": "robustness", "delta": 3.0, "reason": "too strict"},
                {"technology": "alpha", "category": "token_cost", "delta": -1.0, "reason": "no qa part"},
                {"technology": "gamma", "category": "robustness", "delta": 1.0, "reason": "no qa score"},
                {"technology": "zeta", "category": "robustness", "delta": 1.0, "reason": "unknown tech"},
            ],
            "harness_exclusions": [{"test_id": "t3", "reason": "asserts unspecified behaviour"}],
            "commentary": "QA for beta was harsher than for alpha.",
        })
    return cfg, layout


def _score(scores, tech, cat):
    return scores["technologies"][tech]["categories"][cat]


class RelativeScoreTest(unittest.TestCase):
    def test_cases(self) -> None:
        rs = scoring.relative_score
        self.assertEqual(rs(5, 5, 2.5), 10.0)
        self.assertAlmostEqual(rs(10, 5, 2.5), 7.5)
        self.assertAlmostEqual(rs(20, 5, 2.5), 5.0)
        self.assertAlmostEqual(rs(10, 5, 1.0), 9.0)
        self.assertEqual(rs(5000, 5, 2.5), 0.0)                       # clamped at 0
        self.assertEqual(rs(4, 5, 2.5), 10.0)                         # better than "best"
        self.assertAlmostEqual(rs(500, 1000, 2.5, lower_is_better=False), 7.5)
        self.assertEqual(rs(2000, 1000, 2.5, lower_is_better=False), 10.0)
        self.assertEqual(rs(None, 5, 2.5), 0.0)                       # failed metric
        self.assertEqual(rs("fast", 5, 2.5), 0.0)
        self.assertEqual(rs(float("nan"), 5, 2.5), 0.0)
        self.assertEqual(rs(True, 5, 2.5), 0.0)
        self.assertEqual(rs(5, None, 2.5), 10.0)                      # no reference
        self.assertEqual(rs(0, 0, 2.5), 10.0)                         # best 0, value 0
        self.assertEqual(rs(1, 0, 2.5), 0.0)                          # best 0, worse value
        self.assertEqual(rs(0, 10, 2.5, lower_is_better=False), 0.0)  # zero throughput
        self.assertEqual(rs(0, 0, 2.5, lower_is_better=False), 10.0)
        self.assertAlmostEqual(rs(10, 5, None), 7.5)                  # default ppd

    def test_weighted_tokens(self) -> None:
        w = {"input": 1.0, "output": 5.0, "cache_creation": 1.25, "cache_read": 0.1}
        t = {"input_tokens": 100, "output_tokens": 10, "cache_creation_input_tokens": 40,
             "cache_read_input_tokens": 1000}
        self.assertAlmostEqual(scoring.weighted_tokens(t, w), 100 + 50 + 50 + 100)


class RubricTest(unittest.TestCase):
    def test_real_rubric_loads(self) -> None:
        rubric = scoring.load_rubric(load_config())
        ids = [c["id"] for c in rubric["categories"]]
        self.assertIn("token_cost", ids)
        self.assertIn(rubric["default_profile"], rubric["profiles"])
        qa_ids = [c["id"] for c in scoring.qa_categories(rubric)]
        self.assertNotIn("token_cost", qa_ids)
        self.assertNotIn("agent_efficiency", qa_ids)
        self.assertIn("requirements_completeness", qa_ids)      # blend
        self.assertIn("robustness", qa_ids)                     # qa
        for p in rubric["profiles"].values():
            self.assertEqual(set(p), set(ids))

    def test_categories_markdown(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        try:
            rubric = scoring.load_rubric(make_cfg(tmp))
            md = scoring.categories_markdown(rubric)
            lines = md.splitlines()
            self.assertEqual(len(lines), len(QA_CATS))
            self.assertEqual(lines[0], "- `requirements_completeness` — **Requirements completeness**: reqs")
            self.assertNotIn("token_cost", md)
            self.assertIn("token_cost", scoring.categories_markdown(rubric, qa_only=False))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ScoreRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-score-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_calibrated(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp)
        s = scoring.score_run(cfg, layout, calibrated=True)
        self.assertTrue(layout.scores_json.exists())
        self.assertEqual(util.read_json(layout.scores_json)["ranking"], s["ranking"])
        self.assertTrue(s["calibrated"])
        self.assertEqual(s["default_profile"], "p1")
        self.assertEqual([c["id"] for c in s["categories"]][:2],
                         ["requirements_completeness", "functional_correctness"])

        # alpha
        a = lambda c: _score(s, "alpha", c)  # noqa: E731
        self.assertEqual(a("requirements_completeness")["objective"], 10.0)
        self.assertAlmostEqual(a("requirements_completeness")["score"], 9.0)
        self.assertEqual(a("functional_correctness")["objective"], 10.0)   # t3 excluded → 3/3
        self.assertAlmostEqual(a("functional_correctness")["score"], 9.2)
        self.assertEqual(a("functional_correctness")["details"]["excluded_tests"], ["t3"])
        self.assertAlmostEqual(a("performance")["score"], 9.2)
        self.assertAlmostEqual(a("resource_efficiency")["score"], 9.0)
        self.assertAlmostEqual(a("operability")["score"], 8.8)
        self.assertAlmostEqual(a("token_cost")["score"], 7.5)              # 2 USD vs best 1 USD
        self.assertEqual(a("token_cost")["calibration_delta"], 0.0)        # objective-only: ignored
        eff = (7.5 + (10 - 2.5 * math.log2(50 / 20)) + 9.5) / 3
        self.assertAlmostEqual(a("agent_efficiency")["score"], round(eff, 2))
        overall_a = (9.0 + 9.2 + 8.0 + 9.2 + 9.0 + 8.8 + 7.5 + eff) / 8
        self.assertAlmostEqual(s["technologies"]["alpha"]["overall"]["p1"], round(overall_a, 2))
        self.assertAlmostEqual(s["technologies"]["alpha"]["overall"]["p2"], 7.75)

        # beta
        b = lambda c: _score(s, "beta", c)  # noqa: E731
        self.assertAlmostEqual(b("requirements_completeness")["objective"], 5.625, delta=0.006)  # 4.5/8
        self.assertAlmostEqual(b("requirements_completeness")["score"], 5.8125, delta=0.006)
        self.assertEqual(b("functional_correctness")["objective"], 5.0)   # t1 pass, t2 fail (t3 excl, t4 skip)
        self.assertEqual(b("robustness")["qa"], 6.0)
        self.assertEqual(b("robustness")["calibration_delta"], 2.0)       # +3 clamped to +2
        self.assertEqual(b("robustness")["score"], 8.0)
        self.assertAlmostEqual(b("performance")["objective"], 7.5)        # half the throughput
        self.assertAlmostEqual(b("resource_efficiency")["objective"], 5.0)  # 4x the memory
        self.assertEqual(b("operability")["objective"], 5.0)              # build ok, delivery problems
        self.assertAlmostEqual(b("token_cost")["score"], 5.0)
        self.assertAlmostEqual(s["technologies"]["beta"]["overall"]["p2"], 6.5)

        # gamma: failed build, no scorecard
        g = lambda c: _score(s, "gamma", c)  # noqa: E731
        self.assertIsNone(g("requirements_completeness")["score"])
        self.assertIsNone(g("robustness")["score"])
        self.assertEqual(g("robustness")["calibration_delta"], 0.0)
        self.assertEqual(g("functional_correctness")["score"], 0.0)
        self.assertEqual(g("performance")["score"], 0.0)                  # failed to produce metrics
        self.assertEqual(g("operability")["score"], 0.0)
        self.assertEqual(g("token_cost")["score"], 10.0)                  # cheapest
        self.assertEqual(g("agent_efficiency")["score"], 4.0)             # capped
        self.assertTrue(g("agent_efficiency")["details"]["capped"])
        # null renormalisation: 6 non-null categories (0,0,0,0,10,4)
        self.assertAlmostEqual(s["technologies"]["gamma"]["overall"]["p1"], round(14 / 6, 2))
        self.assertEqual(s["technologies"]["gamma"]["overall"]["p2"], 10.0)  # robustness null

        self.assertEqual(s["ranking"], ["alpha", "beta", "gamma"])
        self.assertEqual([s["technologies"][t]["rank"] for t in s["ranking"]], [1, 2, 3])
        w = "\n".join(s["warnings"])
        self.assertIn("gamma: no scorecard.json", w)
        self.assertIn("gamma: no data for requirements_completeness, robustness", w)
        self.assertIn("clamped", w)
        self.assertIn("gamma/robustness adjustment ignored", w)
        self.assertIn("token_cost", w)          # objective-only adjustment rejected
        self.assertIn("zeta", w)
        self.assertEqual(s["calibration"]["harness_exclusions"][0]["test_id"], "t3")

    def test_uncalibrated_uses_disputes(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp)
        s = scoring.score_run(cfg, layout, calibrated=False)
        self.assertTrue(layout.scores_preliminary_json.exists())
        self.assertFalse(layout.scores_json.exists())
        self.assertFalse(s["calibrated"])
        # alpha: no disputes, nothing excluded → 3/4
        self.assertEqual(_score(s, "alpha", "functional_correctness")["objective"], 7.5)
        # beta: its own dispute (t2) excluded → t1, t3 pass → 10
        self.assertEqual(_score(s, "beta", "functional_correctness")["objective"], 10.0)
        self.assertEqual(_score(s, "beta", "robustness")["score"], 6.0)   # no calibration delta

    def test_calibrated_without_calibration_file(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp, with_calibration=False)
        s = scoring.score_run(cfg, layout, calibrated=True)
        self.assertTrue(layout.scores_json.exists())
        self.assertFalse(s["calibrated"])
        self.assertIn("no calibration.json", "\n".join(s["warnings"]))

    def test_single_technology_and_token_fallback(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp, with_calibration=False)
        shutil.rmtree(layout.build_dir("beta"))
        shutil.rmtree(layout.build_dir("gamma"))
        b = util.read_json(layout.build_json("alpha"))
        b["totals"]["total_cost_usd"] = 0          # → weighted tokens
        util.write_json(layout.build_json("alpha"), b)
        s = scoring.score_run(cfg, layout)
        self.assertEqual(s["ranking"], ["alpha"])
        self.assertEqual(_score(s, "alpha", "performance")["objective"], 10.0)
        self.assertEqual(_score(s, "alpha", "token_cost")["score"], 10.0)
        self.assertEqual(_score(s, "alpha", "token_cost")["details"]["basis"], "weighted_tokens")
        self.assertTrue(any("single technology" in n for n in s["notes"]))

    def test_mixed_cost_data_switches_everyone_to_tokens(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp)
        b = util.read_json(layout.build_json("beta"))
        del b["totals"]["total_cost_usd"]
        b["totals"]["output_tokens"] = 1500          # beta: more weighted tokens than the others
        util.write_json(layout.build_json("beta"), b)
        s = scoring.score_run(cfg, layout)
        self.assertEqual(_score(s, "alpha", "token_cost")["details"]["basis"], "weighted_tokens")
        self.assertEqual(_score(s, "alpha", "token_cost")["score"], 10.0)  # identical tokens to gamma
        self.assertLess(_score(s, "beta", "token_cost")["score"], 10.0)

    def test_ties_share_rank_and_null_overall_last(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp)
        # gamma: wipe everything so all categories are null → overall None
        for name in ("summary.json", "acceptance.json", "perf.json"):
            (layout.harness_results("gamma") / name).unlink()
        b = util.read_json(layout.build_json("gamma"))
        b["totals"] = {}
        util.write_json(layout.build_json("gamma"), b)
        # remove perf for all so gamma gets None for perf categories too
        for t in ("alpha", "beta"):
            (layout.harness_results(t) / "perf.json").unlink()
        util.write_json(layout.scorecard("beta"), util.read_json(layout.scorecard("alpha")) | {"technology": "beta"})
        s = scoring.score_run(cfg, layout, calibrated=False)
        self.assertIsNone(s["technologies"]["gamma"]["overall"]["p1"])
        self.assertIsNone(s["technologies"]["gamma"]["rank"])
        self.assertEqual(s["ranking"][-1], "gamma")

    def test_invalid_scorecard_still_used(self) -> None:
        cfg, layout = make_synthetic_run(self.tmp)
        card = util.read_json(layout.scorecard("beta"))
        card["scores"]["robustness"]["score"] = 15          # invalid, clamped to 10
        del card["summary"]
        util.write_json(layout.scorecard("beta"), card)
        s = scoring.score_run(cfg, layout, calibrated=False)
        self.assertEqual(_score(s, "beta", "robustness")["qa"], 10.0)
        self.assertIn("beta: scorecard.json has", "\n".join(s["warnings"]))


if __name__ == "__main__":
    unittest.main()
