"""End-to-end tests of the shared spec harnesses (specs/*/harness) against fixture subjects.

The harness and harness_lib are copied into a temp dir exactly as the helper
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
LIB = ROOT / "harness_lib"
FIXTURES = ROOT / "tests" / "fixtures" / "subjects"
SPEC_REQUIREMENTS = {"FR-1", "FR-2", "FR-3", "FR-4", "FR-5", "FR-6", "IR-1", "NFR-2"}
VALID_TAGS = {"functional", "edge_case", "invalid_input", "robustness", "concurrency", "security", "implied"}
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


@unittest.skipUnless(HARNESS.is_dir(), "spec not present locally (specs are not versioned unless opted in)")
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


LOG_HARNESS = ROOT / "specs" / "log-analyzer" / "harness"
LOG_ADAPTER = ROOT / "tests" / "fixtures" / "adapters" / "loganalyzer_ref.py"
LOG_REQUIREMENTS = {"FR-1", "FR-2", "FR-3", "FR-4", "FR-5", "IR-1"} | {f"HR-{i}" for i in range(1, 6)}
# Planted bugs: (name, original text, replacement, tests that must fail, tests that must still pass)
LOG_MUTANTS = [
    ("pct_floor", "rank, seen = -(-k * requests // 100), 0", "rank, seen = max(1, k * requests // 100), 0",
     {"summary.percentiles_various_sizes"}, {"input.stdin", "top.by_ip"}),
    ("usage_error_on_stdout", 'print(f"log-analyzer: {e}", file=sys.stderr)', 'print(f"log-analyzer: {e}")',
     {"errors.limit_not_a_number", "errors.unknown_option"}, {"errors.missing_file", "top.as_many_as_asked"}),
    ("least_frequent_first", "key=lambda kv: (-kv[1], kv[0])", "key=lambda kv: (kv[1], kv[0])",
     {"top.by_path", "top.as_many_as_asked"}, {"summary.counts", "top.no_requests"}),
    ("no_leap_years", "leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)", "leap = y % 4 == 0",
     {"parse.impossible_timestamps"}, {"parse.valid_lines_of_every_kind"}),
]


@unittest.skipUnless(LOG_HARNESS.is_dir(), "spec not present locally (specs are not versioned unless opted in)")
class LogAnalyzerHarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="test-log-harness-"))
        shutil.copytree(LOG_HARNESS, cls.tmp / "harness", ignore=IGNORE)
        shutil.copytree(LIB, cls.tmp / "harness" / "harness_lib", ignore=IGNORE)
        shutil.copytree(FIXTURES / "loganalyzer_ref", cls.tmp / "ref", ignore=IGNORE)
        cls.env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "HARNESS_PERF_SCALE")}
        cls.env["HARNESS_ADAPTER"] = str(LOG_ADAPTER)
        cmds = {"ref": ["bash", "harness/run_acceptance.sh", "ref", "out_ref"],
                "perf": ["bash", "harness/run_perf.sh", "ref", "out_perf"]}
        for name, old, new, _, _ in LOG_MUTANTS:
            shutil.copytree(cls.tmp / "ref", cls.tmp / name)
            src = cls.tmp / name / "loganalyzer.py"
            text = src.read_text()
            assert old in text, name
            src.write_text(text.replace(old, new, 1))
            cmds[name] = ["bash", "harness/run_acceptance.sh", name, f"out_{name}"]
        procs = {n: subprocess.Popen(c, cwd=cls.tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     env=dict(cls.env, HARNESS_PERF_SCALE="0.02") if n == "perf" else cls.env)
                 for n, c in cmds.items()}
        cls.results = {}
        for n, p in procs.items():
            out, _ = p.communicate(timeout=600)
            cls.results[n] = (p.returncode, out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _acceptance(self, name: str) -> dict:
        rc, out = self.results[name]
        self.assertIn(rc, (0, 1), out)
        return json.loads((self.tmp / f"out_{name}" / "acceptance.json").read_text())

    def test_reference_passes_everything(self):
        doc = self._acceptance("ref")
        self.assertGreaterEqual(doc["total"], 45)
        bad = [(t["id"], t["message"][:300]) for t in doc["tests"] if t["status"] not in ("passed", "skipped")]
        self.assertEqual(bad, [])
        self.assertTrue(all(set(t["tags"]) <= VALID_TAGS and t["tags"] for t in doc["tests"]))
        covered = {r for t in doc["tests"] for r in t["requirements"]}
        self.assertTrue(LOG_REQUIREMENTS <= covered, LOG_REQUIREMENTS - covered)

    def test_planted_bugs_are_caught(self):
        for name, _, _, must_fail, must_pass in LOG_MUTANTS:
            with self.subTest(name):
                status = {t["id"]: t["status"] for t in self._acceptance(name)["tests"]}
                self.assertEqual({i for i in must_fail if status.get(i) != "failed"}, set())
                self.assertEqual({i for i in must_pass if status.get(i) != "passed"}, set())

    def test_perf_small_scale(self):
        rc, out = self.results["perf"]
        self.assertEqual(rc, 0, out)
        doc = json.loads((self.tmp / "out_perf" / "perf.json").read_text())
        self.assertEqual({m["name"] for m in doc["metrics"]},
                         {"wall_time_summary_s", "wall_time_top_s", "peak_rss_mb", "memory_growth_ratio_4x",
                          "startup_time_ms"})
        for m in doc["metrics"]:
            self.assertIsNotNone(m["value"], m)
        self.assertLess(next(m["value"] for m in doc["metrics"] if m["name"] == "memory_growth_ratio_4x"), 1.5)
        self.assertIn("NFR-1", doc["notes"])



MR_HARNESS = ROOT / "specs" / "meeting-rooms" / "harness"
MR_ADAPTER = ROOT / "tests" / "fixtures" / "adapters" / "meetingrooms_ref.py"
MR_REQUIREMENTS = {f"FR-{i}" for i in range(1, 7)} | {"IR-1"} | {f"HR-{i}" for i in range(1, 15)}
MR_MUTANTS = [
    ("buffered_journal", "        self.f.flush()\n        os.fsync(self.f.fileno())\n", "",
     {"persist.crash_during_writes"}, {"persist.restart_keeps_bookings", "bookings.overlap_refused"}),
    ("no_etag", "            if self.etag and self.rooms is not None:", "            if False:",
     {"directory.revalidates_with_etag"}, {"directory.normal_use_is_cheap"}),
    ("no_single_flight", "                if not self.fetching:", "                if True:",
     {"directory.one_call_for_many_clients"}, {"directory.failing"}),
    ("no_stale", "                self.last_error = err\n", "                self.last_error = err\n                self.rooms = None\n",
     {"directory.failing", "directory.unreachable"}, {"directory.no_data_yet"}),
    ("keys_not_persisted", "                    if rec.get(\"key\"):", "                    if False:",
     {"retry.after_crash"}, {"retry.same_booking_again"}),
    ("closed_intervals", "< end and start < parse_time(b[\"end\"], \"\")", "<= end and start <= parse_time(b[\"end\"], \"\")",
     {"bookings.back_to_back"}, {"bookings.overlap_refused"}),
    ("starts_in_period", "        if (lo and e <= lo)", "        if (lo and s < lo)",
     {"bookings.period_overlaps"}, {"bookings.find_in_period"}),
    ("past_allowed", "    if end <= datetime.now(timezone.utc):", "    if False:",
     {"rules.meeting_already_over"}, {"rules.length_and_grid"}),
    ("offset_dropped", "    return t.astimezone(timezone.utc)", "    return t.replace(tzinfo=timezone.utc)",
     {"rules.other_utc_offset"}, {"bookings.book_and_look_up"}),
]


@unittest.skipUnless(MR_HARNESS.is_dir(), "spec not present locally (specs are not versioned unless opted in)")
class MeetingRoomsHarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="test-mr-harness-"))
        shutil.copytree(MR_HARNESS, cls.tmp / "harness", ignore=IGNORE)
        shutil.copytree(LIB, cls.tmp / "harness" / "harness_lib", ignore=IGNORE)
        shutil.copytree(FIXTURES / "meetingrooms_ref", cls.tmp / "ref", ignore=IGNORE)
        cls.env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "HARNESS_PERF_SCALE")}
        cls.env["HARNESS_ADAPTER"] = str(MR_ADAPTER)
        cmds = {"ref": ["bash", "harness/run_acceptance.sh", "ref", "out_ref"],
                "perf": ["bash", "harness/run_perf.sh", "ref", "out_perf"]}
        for name, old, new, _, _ in MR_MUTANTS:
            shutil.copytree(cls.tmp / "ref", cls.tmp / name)
            src = cls.tmp / name / "app.py"
            text = src.read_text()
            assert old in text, name
            src.write_text(text.replace(old, new, 1))
            cmds[name] = ["bash", "harness/run_acceptance.sh", name, f"out_{name}"]
        procs = {n: subprocess.Popen(c, cwd=cls.tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     env=dict(cls.env, HARNESS_PERF_SCALE="0.02") if n == "perf" else cls.env)
                 for n, c in cmds.items()}
        cls.results = {}
        for n, p in procs.items():
            out, _ = p.communicate(timeout=900)
            cls.results[n] = (p.returncode, out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _acceptance(self, name: str) -> dict:
        rc, out = self.results[name]
        self.assertIn(rc, (0, 1), out)
        return json.loads((self.tmp / f"out_{name}" / "acceptance.json").read_text())

    def test_reference_passes_everything(self):
        doc = self._acceptance("ref")
        self.assertGreaterEqual(doc["total"], 40)
        bad = [(t["id"], t["message"][:300]) for t in doc["tests"] if t["status"] not in ("passed", "skipped")]
        self.assertEqual(bad, [])
        self.assertTrue(all(set(t["tags"]) <= VALID_TAGS and t["tags"] for t in doc["tests"]))
        covered = {r for t in doc["tests"] for r in t["requirements"]}
        self.assertTrue(MR_REQUIREMENTS <= covered, MR_REQUIREMENTS - covered)

    def test_planted_bugs_are_caught(self):
        for name, _, _, must_fail, must_pass in MR_MUTANTS:
            with self.subTest(name):
                status = {t["id"]: t["status"] for t in self._acceptance(name)["tests"]}
                self.assertEqual({i for i in must_fail if status.get(i) != "failed"}, set())
                self.assertEqual({i for i in must_pass if status.get(i) != "passed"}, set())

    def test_perf_small_scale(self):
        rc, out = self.results["perf"]
        self.assertEqual(rc, 0, out)
        doc = json.loads((self.tmp / "out_perf" / "perf.json").read_text())
        self.assertEqual({m["name"] for m in doc["metrics"]},
                         {"startup_s", "mixed_rps", "read_p99_ms", "write_p99_ms",
                          "directory_calls"})
        for m in doc["metrics"]:
            self.assertIsNotNone(m["value"], m)
            self.assertFalse(m.get("error"), m)
        self.assertIn("NFR-1", doc["notes"])


TC_HARNESS = ROOT / "specs" / "team-chess" / "harness"
TC_ADAPTER = ROOT / "tests" / "fixtures" / "adapters" / "teamchess_ref.py"
TC_REQUIREMENTS = {f"FR-{i}" for i in range(1, 9)} | {"IR-1"} | {f"HR-{i}" for i in range(1, 11)}
TC_MUTANTS = [
    ("buffered_journal", "        self.f.flush()\n        os.fsync(self.f.fileno())\n", "",
     {"crash.position_and_moves", "crash.while_playing"}, {"setup.start_position", "legal.first_round"}),
    ("corners_exist", "for r in range(1, 21) if not missing(c, r)}", "for r in range(1, 21)}",
     {"moves.off_the_board", "moves.sliders_and_corner_diagonal"}, {"setup.start_position"}),
    ("check_enforced", "            self.log({\"from\": frm, \"to\": to})\n",
     "            b, old = self.pos.b, (self.pos.b[i], self.pos.b[j])\n"
     "            b[i], b[j] = None, old[0]\n"
     "            king = next(x for x in NAMES if b[x] == (\"K\", player))\n"
     "            bad = any(b[x] and b[x][1] % 4 != player % 4 and king in self.pos.reach(x) for x in NAMES)\n"
     "            b[i], b[j] = old\n"
     "            if bad:\n"
     "                raise ApiError(422, \"illegal_move\", \"check\")\n"
     "            self.log({\"from\": frm, \"to\": to})\n",
     {"moves.king_may_be_attacked"}, {"legal.first_round", "refuse.against_the_rules"}),
    ("queen_on_last_row_only", "if kind == \"P\" and self.b[j + AHEAD[player % 4]] is WALL:",
     "if kind == \"P\" and (j // W in (2, 21) or j % W in (2, 21)):",
     {"promotion.side_strip"}, {"promotion.far_edge"}),
    ("lost_turn_to_teammate", "            self.turn = (self.turn + 1) % 8\n",
     "            self.turn = (self.turn + 1) % 8\n"
     "            if self.out[self.turn] and not self.out[(self.turn + 4) % 8]:\n"
     "                self.turn = (self.turn + 4) % 8\n",
     {"out.one_turn_per_round", "out.next_player_is_the_victim"}, {"legal.opening_40_moves"}),
    ("pieces_removed_at_once", "heir = None if self.out[mate] else mate", "heir = None",
     {"out.pieces_go_to_teammate", "out.teammate_plays_the_pieces"}, {"out.player_is_out"}),
    ("team_stays_on_board", "self.b[i] = None if heir is None else", "self.b[i] = self.b[i] if heir is None else",
     {"out.team_is_removed"}, {"out.pieces_go_to_teammate"}),
    ("plays_on_after_the_end", "            if self.pos.winner is not None:\n                raise ApiError(409",
     "            if False:\n                raise ApiError(409",
     {"end.nothing_moves_any_more"}, {"end.last_team_wins"}),
    ("teammates_pieces_movable", "self.pos.b[i][1] != player or", "self.pos.b[i][1] % 4 != player % 4 or",
     {"refuse.teammates_pieces"}, {"refuse.other_peoples_pieces"}),
    ("no_lock_on_moves", "        with self.lock:\n            player = ", "        if True:\n            player = ",
     {"conc.same_move_many_times"}, {"legal.opening_40_moves", "conc.one_seat_many_people"}),
    ("seat_not_checked", "            if player is None:\n", "            player = self.pos.turn\n            if player is None:\n",
     {"seat.made_up_secret", "seat.of_another_player", "seat.of_another_game"}, {"setup.seat_taken"}),
    ("tokens_shown", "\"moves\": len(self.moves),", "\"moves\": len(self.moves), \"tokens\": self.tokens,",
     {"seat.secrets_stay_secret"}, {"seat.made_up_secret"}),
    ("seats_lost_in_crash", "self.tokens[rec[\"seat\"] - 1] = rec[\"token\"]", "pass",
     {"crash.seats", "crash.game_goes_on"}, {"seat.made_up_secret"}),
]


@unittest.skipUnless(TC_HARNESS.is_dir(), "spec not present locally (specs are not versioned unless opted in)")
class TeamChessHarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="test-tc-harness-"))
        shutil.copytree(TC_HARNESS, cls.tmp / "harness", ignore=IGNORE)
        shutil.copytree(LIB, cls.tmp / "harness" / "harness_lib", ignore=IGNORE)
        shutil.copytree(FIXTURES / "teamchess_ref", cls.tmp / "ref", ignore=IGNORE)
        cls.env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "HARNESS_PERF_SCALE")}
        cls.env["HARNESS_ADAPTER"] = str(TC_ADAPTER)
        cmds = {"ref": ["bash", "harness/run_acceptance.sh", "ref", "out_ref"],
                "perf": ["bash", "harness/run_perf.sh", "ref", "out_perf"]}
        for name, old, new, _, _ in TC_MUTANTS:
            shutil.copytree(cls.tmp / "ref", cls.tmp / name)
            src = cls.tmp / name / "app.py"
            text = src.read_text()
            assert old in text, name
            src.write_text(text.replace(old, new, 1))
            cmds[name] = ["bash", "harness/run_acceptance.sh", name, f"out_{name}"]
        procs = {n: subprocess.Popen(c, cwd=cls.tmp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     env=dict(cls.env, HARNESS_PERF_SCALE="0.02") if n == "perf" else cls.env)
                 for n, c in cmds.items()}
        cls.results = {}
        for n, p in procs.items():
            out, _ = p.communicate(timeout=900)
            cls.results[n] = (p.returncode, out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _acceptance(self, name: str) -> dict:
        rc, out = self.results[name]
        self.assertIn(rc, (0, 1), out)
        return json.loads((self.tmp / f"out_{name}" / "acceptance.json").read_text())

    def test_reference_passes_everything(self):
        doc = self._acceptance("ref")
        self.assertGreaterEqual(doc["total"], 45)
        bad = [(t["id"], t["message"][:300]) for t in doc["tests"] if t["status"] not in ("passed", "skipped")]
        self.assertEqual(bad, [])
        self.assertTrue(all(set(t["tags"]) <= VALID_TAGS and t["tags"] for t in doc["tests"]))
        covered = {r for t in doc["tests"] for r in t["requirements"]}
        self.assertTrue(TC_REQUIREMENTS <= covered, TC_REQUIREMENTS - covered)

    def test_planted_bugs_are_caught(self):
        for name, _, _, must_fail, must_pass in TC_MUTANTS:
            with self.subTest(name):
                status = {t["id"]: t["status"] for t in self._acceptance(name)["tests"]}
                self.assertEqual({i for i in must_fail if status.get(i) != "failed"}, set())
                self.assertEqual({i for i in must_pass if status.get(i) != "passed"}, set())

    def test_perf_small_scale(self):
        rc, out = self.results["perf"]
        self.assertEqual(rc, 0, out)
        doc = json.loads((self.tmp / "out_perf" / "perf.json").read_text())
        self.assertEqual({m["name"] for m in doc["metrics"]},
                         {"legal_moves_rps", "move_p99_ms", "view_p99_ms", "peak_rss_mb", "restart_s"})
        for m in doc["metrics"]:
            self.assertIsNotNone(m["value"], m)
            self.assertFalse(m.get("error"), m)
        self.assertIn("NFR-1", doc["notes"])


if __name__ == "__main__":
    unittest.main()
