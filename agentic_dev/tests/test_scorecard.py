"""scorecard.validate() and scorecard.sanitize_calibration() (ARCHITECTURE.md §7.4, §8)."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentic_bench import scorecard  # noqa: E402

REQ_IDS = ["FR-1", "FR-2", "NFR-1"]
QA_CATS = ["requirements_completeness", "robustness", "code_quality"]
ALL_CATS = QA_CATS + ["token_cost"]


def valid_card(tech: str = "go", req_ids=REQ_IDS, cats=QA_CATS) -> dict:
    return {
        "schema_version": "1.0",
        "technology": tech,
        "summary": "Solid delivery with a few robustness gaps.",
        "requirements": [{"id": r, "status": "pass", "evidence": "harness"} for r in req_ids],
        "tests_performed": [
            {"name": "empty stdin", "kind": "invalid_input", "result": "pass", "details": "exit 0"},
            {"name": "review", "kind": "review", "result": "info"},
        ],
        "issues": [{"severity": "major", "category": "robustness", "title": "crash on NUL",
                    "details": "segfault", "evidence": "evidence/nul.log"}],
        "harness_disputes": [{"test_id": "cli.x", "reason": "harness bug"}],
        "extensibility_probe": {"attempted": True, "succeeded": True, "summary": "added --exclude",
                                "difficulty": "easy"},
        "scores": {c: {"score": 7.5, "confidence": "medium", "justification": "because",
                       "evidence": ["evidence/a.log"]} for c in cats},
        "strengths": ["fast"],
        "weaknesses": ["terse docs"],
    }


def _validate(card, **kw):
    return scorecard.validate(card, REQ_IDS, QA_CATS, all_category_ids=ALL_CATS, **kw)


def _set(path: str, value):
    """Mutation: set a dotted path (list indices allowed); value DELETE removes it."""
    def mutate(card):
        node = card
        keys = path.split(".")
        for k in keys[:-1]:
            node = node[int(k)] if isinstance(node, list) else node[k]
        last = keys[-1]
        if value is DELETE:
            if isinstance(node, list):
                del node[int(last)]
            else:
                del node[last]
        elif isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value
    return mutate


DELETE = object()


class ValidateTest(unittest.TestCase):
    def test_valid_card(self) -> None:
        self.assertEqual(_validate(valid_card()), [])
        self.assertEqual(_validate(valid_card(), technology="go"), [])

    def test_harness_disputes_optional(self) -> None:
        card = valid_card()
        del card["harness_disputes"]
        self.assertEqual(_validate(card), [])

    def test_not_an_object(self) -> None:
        for bad in (None, [], "x", 3):
            errs = _validate(bad)
            self.assertEqual(len(errs), 1)
            self.assertIn("JSON object", errs[0])

    def test_each_rule(self) -> None:
        cases = [
            # (mutation, expected substring)
            (_set("summary", DELETE), "missing required top-level key `summary`"),
            (_set("scores", DELETE), "`scores`"),
            (_set("schema_version", "2.0"), "schema_version"),
            (_set("technology", ""), "technology"),
            (_set("summary", "  "), "summary"),
            (_set("requirements", {}), "requirements: must be a list"),
            (_set("requirements.0.status", "done"), "requirements[0] (FR-1).status"),
            (_set("requirements.1.id", "FR-9"), "unknown requirement id 'FR-9'"),
            (_set("requirements.2", {"id": "FR-1", "status": "pass"}), "FR-1 appears 2 times"),
            (_set("requirements.2", DELETE), "missing requirement ids NFR-1"),
            (_set("requirements.0.evidence", 3), "evidence: must be a string"),
            (_set("tests_performed", None), "tests_performed: must be a list"),
            (_set("tests_performed.0.kind", "smoke"), "tests_performed[0].kind"),
            (_set("tests_performed.0.result", "ok"), "tests_performed[0].result"),
            (_set("tests_performed.0.name", ""), "tests_performed[0].name"),
            (_set("issues.0.severity", "blocker"), "issues[0].severity"),
            (_set("issues.0.category", "vibes"), "issues[0].category"),
            (_set("issues.0.title", ""), "issues[0].title"),
            (_set("harness_disputes.0.test_id", ""), "harness_disputes[0].test_id"),
            (_set("harness_disputes.0.reason", None), "harness_disputes[0].reason"),
            (_set("harness_disputes", "cli.x"), "harness_disputes: must be a list"),
            (_set("extensibility_probe", []), "extensibility_probe: must be an object"),
            (_set("extensibility_probe.attempted", "yes"), "extensibility_probe.attempted"),
            (_set("extensibility_probe.succeeded", None), "extensibility_probe.succeeded"),
            (_set("extensibility_probe.difficulty", "medium"), "extensibility_probe.difficulty"),
            (_set("extensibility_probe.summary", 1), "extensibility_probe.summary"),
            (_set("scores.code_quality", DELETE), "missing categories code_quality"),
            (_set("scores.token_cost", {"score": 5, "confidence": "low", "justification": "x"}),
             "unexpected categories token_cost"),
            (_set("scores.robustness.score", 11), "between 0 and 10"),
            (_set("scores.robustness.score", -1), "between 0 and 10"),
            (_set("scores.robustness.score", 7.25), "one decimal"),
            (_set("scores.robustness.score", "7"), "must be a number"),
            (_set("scores.robustness.score", True), "must be a number"),
            (_set("scores.robustness.score", float("nan")), "must be a number"),
            (_set("scores.robustness.confidence", "sure"), "scores.robustness.confidence"),
            (_set("scores.robustness.justification", ""), "scores.robustness.justification"),
            (_set("scores.robustness.evidence", "a.log"), "scores.robustness.evidence"),
            (_set("scores.robustness", 7), "scores.robustness: must be an object"),
            (_set("strengths", "fast"), "strengths: must be a list"),
            (_set("weaknesses.0", 3), "weaknesses[0]"),
        ]
        for mutate, needle in cases:
            card = valid_card()
            mutate(card)
            with self.subTest(needle=needle):
                errs = _validate(card)
                self.assertTrue(errs, f"expected an error containing {needle!r}")
                self.assertTrue(any(needle in e for e in errs), errs)

    def test_probe_consistency(self) -> None:
        cases = [
            ({"attempted": False, "succeeded": False, "summary": "", "difficulty": "easy"}, "not_attempted"),
            ({"attempted": True, "succeeded": False, "summary": "", "difficulty": "not_attempted"}, "contradicts"),
            ({"attempted": False, "succeeded": True, "summary": "", "difficulty": "not_attempted"},
             "requires attempted"),
            ({"attempted": True, "succeeded": True, "summary": "", "difficulty": "failed"}, "contradicts"),
        ]
        for probe, needle in cases:
            card = valid_card()
            card["extensibility_probe"] = probe
            with self.subTest(probe=probe):
                self.assertTrue(any(needle in e for e in _validate(card)), _validate(card))
        ok = valid_card()
        ok["extensibility_probe"] = {"attempted": False, "succeeded": False, "summary": "no time",
                                     "difficulty": "not_attempted"}
        self.assertEqual(_validate(ok), [])

    def test_technology_must_match_when_given(self) -> None:
        errs = _validate(valid_card("python"), technology="go")
        self.assertTrue(any("must be 'go'" in e for e in errs), errs)

    def test_issue_category_defaults_to_qa_categories(self) -> None:
        card = valid_card()
        card["issues"][0]["category"] = "token_cost"
        self.assertTrue(scorecard.validate(card, REQ_IDS, QA_CATS))
        self.assertEqual(scorecard.validate(card, REQ_IDS, QA_CATS, all_category_ids=ALL_CATS), [])

    def test_integer_and_boundary_scores(self) -> None:
        card = valid_card()
        card["scores"]["robustness"]["score"] = 0
        card["scores"]["code_quality"]["score"] = 10
        card["scores"]["requirements_completeness"]["score"] = 9.9
        self.assertEqual(_validate(card), [])

    def test_errors_are_strings_and_mention_allowed_values(self) -> None:
        card = valid_card()
        card["requirements"][0]["status"] = "ok"
        errs = _validate(card)
        self.assertTrue(all(isinstance(e, str) for e in errs))
        self.assertIn("not_implemented", errs[0])


class SanitizeCalibrationTest(unittest.TestCase):
    def test_drops_invalid_entries(self) -> None:
        raw = {
            "schema_version": "1.0",
            "adjustments": [
                {"technology": "go", "category": "robustness", "delta": -1, "reason": "lenient"},
                {"technology": "zig", "category": "robustness", "delta": 1},
                {"technology": "go", "category": "token_cost", "delta": 1},
                {"technology": "go", "category": "robustness", "delta": "big"},
                "nonsense",
            ],
            "harness_exclusions": [{"test_id": "cli.x", "reason": "bad test"}, {"reason": "?"}, "cli.y"],
            "commentary": "ok",
        }
        clean, warnings = scorecard.sanitize_calibration(copy.deepcopy(raw), ["go", "python"], QA_CATS)
        self.assertEqual(clean["adjustments"], [{"technology": "go", "category": "robustness",
                                                 "delta": -1.0, "reason": "lenient"}])
        self.assertEqual([e["test_id"] for e in clean["harness_exclusions"]], ["cli.x", "cli.y"])
        self.assertEqual(clean["commentary"], "ok")
        self.assertEqual(len(warnings), 5, warnings)

    def test_not_an_object(self) -> None:
        clean, warnings = scorecard.sanitize_calibration([], ["go"], QA_CATS)
        self.assertEqual(clean["adjustments"], [])
        self.assertEqual(len(warnings), 1)


if __name__ == "__main__":
    unittest.main()
