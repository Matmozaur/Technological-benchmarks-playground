"""End-to-end test of the shared smoke-wordfreq harness (specs/smoke-wordfreq/harness).

The harness and harness_lib are copied into a temp dir exactly as the orchestrator
does (harness_lib → <harness>/harness_lib/), then run with relative paths against
the reference and the deliberately buggy fixture subjects.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "specs" / "smoke-wordfreq" / "harness"
LIB = ROOT / "plugins" / "qa-toolkit" / "harness_lib"
FIXTURES = ROOT / "tests" / "fixtures" / "subjects"
SPEC_REQUIREMENTS = {"FR-1", "FR-2", "FR-3", "FR-4", "FR-5", "FR-6", "IR-1", "NFR-2"}
VALID_TAGS = {"functional", "edge_case", "invalid_input", "robustness", "concurrency", "security"}
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "harness_lib")

# Tests the buggy subject (tie order by first appearance, usage errors exit 1) must fail …
BUGGY_MUST_FAIL = {
    "output.ties_by_word_ascending", "output.ties_byte_order_digits_first", "output.ties_prefix_ordering",
    "output.spec_example_top2", "top.cut_after_tie_ordering", "json.spec_example",
    "errors.unknown_long_option", "errors.top_zero", "errors.top_missing_value", "errors.format_unknown",
    "errors.two_files", "errors.min_length_zero",
}
# … and tests unaffected by those bugs that it must pass.
BUGGY_MUST_PASS = {
    "input.file_argument", "input.dash_reads_stdin", "words.case_insensitive", "words.invalid_utf8_bytes",
    "words.long_word_10mb", "output.text_format_exact", "output.sorted_by_count_desc", "json.shape_exact_keys",
    "json.empty_input", "errors.missing_file", "errors.file_is_directory", "min_length.filters_short_words",
    "errors.stderr_single_line", "robust.parallel_invocations",
}


class SmokeHarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="test-smoke-harness-"))
        shutil.copytree(HARNESS, cls.tmp / "harness", ignore=IGNORE)
        shutil.copytree(LIB, cls.tmp / "harness" / "harness_lib", ignore=IGNORE)
        shutil.copytree(FIXTURES / "wordfreq_ref", cls.tmp / "ref", ignore=IGNORE)
        shutil.copytree(FIXTURES / "wordfreq_buggy", cls.tmp / "buggy", ignore=IGNORE)
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "HARNESS_PERF_SCALE")}
        cls.env = env
        # Run the three harness invocations concurrently (they are independent);
        # relative paths, cwd = the temp dir, like the orchestrator's phase B0.
        cmds = {
            "ref": ["bash", "harness/run_acceptance.sh", "ref", "out_ref"],
            "buggy": ["bash", "harness/run_acceptance.sh", "buggy", "out_buggy"],
            "perf": ["bash", "harness/run_perf.sh", "ref", "out_perf"],
        }
        procs = {}
        for name, cmd in cmds.items():
            e = dict(env, HARNESS_PERF_SCALE="0.01") if name == "perf" else env
            procs[name] = subprocess.Popen(cmd, cwd=cls.tmp, env=e, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True)
        cls.results = {}
        for name, p in procs.items():
            out, _ = p.communicate(timeout=300)
            cls.results[name] = (p.returncode, out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _acceptance(self, name: str) -> dict:
        rc, out = self.results[name]
        self.assertEqual(rc, 0, out)
        return json.loads((self.tmp / f"out_{name}" / "acceptance.json").read_text())

    def _check_shape(self, doc: dict) -> None:
        self.assertEqual(set(doc), {"schema_version", "total", "passed", "failed", "errored", "skipped",
                                    "duration_s", "tests"})
        self.assertEqual(doc["total"], len(doc["tests"]))
        self.assertEqual(doc["total"], doc["passed"] + doc["failed"] + doc["errored"] + doc["skipped"])
        ids = [t["id"] for t in doc["tests"]]
        self.assertEqual(len(ids), len(set(ids)), "duplicate test ids")
        for t in doc["tests"]:
            self.assertEqual(set(t), {"id", "requirements", "tags", "status", "duration_s", "message"})
            self.assertIn(t["status"], {"passed", "failed", "errored", "skipped"})
            self.assertTrue(set(t["tags"]) <= VALID_TAGS, t)
            self.assertTrue(t["tags"], f"{t['id']} has no tag")

    def test_reference_subject_passes_everything(self):
        doc = self._acceptance("ref")
        self._check_shape(doc)
        self.assertGreaterEqual(doc["total"], 80)
        bad = [(t["id"], t["status"], t["message"][:300]) for t in doc["tests"]
               if t["status"] not in ("passed", "skipped")]
        self.assertEqual(bad, [])
        skipped = {t["id"] for t in doc["tests"] if t["status"] == "skipped"}
        self.assertTrue(skipped <= {"errors.permission_denied"}, skipped)  # only when running as root
        covered = {r for t in doc["tests"] for r in t["requirements"]}
        self.assertTrue(SPEC_REQUIREMENTS <= covered, SPEC_REQUIREMENTS - covered)
        self.assertTrue((self.tmp / "out_ref" / "acceptance.log").is_file())

    def test_buggy_subject_fails_the_expected_tests(self):
        doc = self._acceptance("buggy")
        self._check_shape(doc)
        status = {t["id"]: t["status"] for t in doc["tests"]}
        self.assertEqual(doc["errored"], 0, [t for t in doc["tests"] if t["status"] == "errored"])
        not_failed = {i for i in BUGGY_MUST_FAIL if status.get(i) != "failed"}
        self.assertEqual(not_failed, set(), "expected failures that did not fail")
        not_passed = {i for i in BUGGY_MUST_PASS if status.get(i) != "passed"}
        self.assertEqual(not_passed, set(), "tests unaffected by the bugs must pass")
        # every usage-error test catches the wrong exit code
        usage = [i for i in status if i.startswith("errors.") and i not in BUGGY_MUST_PASS
                 and not i.startswith(("errors.missing_file", "errors.file_is", "errors.permission",
                                       "errors.repeated", "errors.weird", "errors.success"))]
        self.assertTrue(usage)
        self.assertEqual([i for i in usage if status[i] != "failed"], [])
        msg = next(t["message"] for t in doc["tests"] if t["id"] == "errors.top_zero")
        self.assertIn("expected exit code 2, got exit code 1", msg)

    def test_perf_small_scale(self):
        rc, out = self.results["perf"]
        self.assertEqual(rc, 0, out)
        doc = json.loads((self.tmp / "out_perf" / "perf.json").read_text())
        self.assertEqual(set(doc), {"schema_version", "metrics", "notes"})
        self.assertEqual(doc["schema_version"], "1.0")
        names = {m["name"] for m in doc["metrics"]}
        self.assertEqual(names, {
            "throughput_mb_per_s", "wall_time_large_input_s", "wall_time_unique_words_s",
            "peak_rss_large_input_mb", "peak_rss_unique_words_mb", "memory_growth_ratio_4x",
            "startup_time_ms", "baseline_rss_mb"})
        for m in doc["metrics"]:
            self.assertIsNotNone(m["value"], m)
            self.assertGreater(m["value"], 0, m)
            self.assertIn(m["better"], ("higher", "lower"))
            self.assertIn(m["kind"], ("performance", "resource"))
            self.assertTrue(m["unit"] and m["description"])
        kinds = {m["kind"] for m in doc["metrics"]}
        self.assertEqual(kinds, {"performance", "resource"})
        self.assertIn("NFR-1", doc["notes"])
        self.assertTrue((self.tmp / "out_perf" / "perf_details.json").is_file())

    def test_perf_never_crashes_on_a_broken_subject(self):
        broken = self.tmp / "broken"
        (broken / "scripts").mkdir(parents=True)
        (broken / "scripts" / "run.sh").write_text("#!/usr/bin/env bash\necho nope >&2\nexit 5\n")
        r = subprocess.run(["bash", str(self.tmp / "harness" / "run_perf.sh"), str(broken), str(self.tmp / "out_broken")],
                           env=dict(self.env, HARNESS_PERF_SCALE="0.01"), capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads((self.tmp / "out_broken" / "perf.json").read_text())
        self.assertEqual(len(doc["metrics"]), 8)
        for m in doc["metrics"]:
            self.assertIsNone(m["value"])
            self.assertIn("code 5", m["error"])

    def test_acceptance_on_missing_subject_still_writes_json(self):
        r = subprocess.run(["bash", str(self.tmp / "harness" / "run_acceptance.sh"), str(self.tmp / "nothing-here"),
                            str(self.tmp / "out_missing")], env=self.env, capture_output=True, text=True, timeout=120,
                           cwd="/")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads((self.tmp / "out_missing" / "acceptance.json").read_text())
        self.assertGreaterEqual(doc["total"], 80)
        self.assertLessEqual(doc["passed"], 2, [t["id"] for t in doc["tests"] if t["status"] == "passed"])

    def test_discovery_self_check(self):
        r = subprocess.run([sys.executable, "-B", "-m", "harness_lib.runner", "--tests", "harness/tests", "--list"],
                           cwd=self.tmp, env=dict(self.env, PYTHONPATH=str(self.tmp / "harness")),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("requirements covered: FR-1, FR-2, FR-3, FR-4, FR-5, FR-6, IR-1, NFR-2", r.stdout)


if __name__ == "__main__":
    unittest.main()
