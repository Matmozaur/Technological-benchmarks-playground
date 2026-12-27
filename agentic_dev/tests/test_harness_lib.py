"""Unit tests for agentic_dev/harness_lib (the shared black-box harness library)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LIB_PARENT = ROOT
FIXTURES = ROOT / "tests" / "fixtures" / "subjects"
if str(LIB_PARENT) not in sys.path:
    sys.path.insert(0, str(LIB_PARENT))

import harness_lib  # noqa: E402
from harness_lib import ServerStartError, Subject, measure, perf, run_tests  # noqa: E402

LOAD_SERVER = """
exec python3 -c '
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
seen = set()
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def answer(self, status, body=b"ok", **headers):
        self.send_response(status)
        for k, v in headers.items(): self.send_header(k.replace("_", "-"), v)
        if status != 204 and "Transfer_Encoding" not in headers and "Connection" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        self.answer(200, self.rfile.read(int(self.headers["Content-Length"])))
    def do_GET(self):
        p = self.path
        if p.startswith("/once/"):
            again = p in seen
            seen.add(p)
            self.answer(409 if again else 200)
        elif p == "/chunked": self.answer(200, b"3\\r\\nabc\\r\\n2;x=y\\r\\nde\\r\\n0\\r\\n\\r\\n", Transfer_Encoding="chunked")
        elif p == "/close":
            self.answer(200, b"until the end", Connection="close")
            self.close_connection = True
        elif p == "/empty": self.answer(204, b"")
        elif p == "/health": self.answer(200)
        else: self.answer(404)
ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), H).serve_forever()
'
"""
ACCEPTANCE_KEYS = {"schema_version", "total", "passed", "failed", "errored", "skipped", "duration_s", "tests"}
TEST_KEYS = {"id", "requirements", "tags", "status", "duration_s", "message"}


def make_subject(root: Path, run_sh: str, delivery: dict | str | None = None) -> Path:
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "run.sh").write_text("#!/usr/bin/env bash\n" + textwrap.dedent(run_sh))
    if isinstance(delivery, dict):
        (root / "delivery.json").write_text(json.dumps(delivery))
    elif isinstance(delivery, str):
        (root / "delivery.json").write_text(delivery)
    return root


def wait_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not measure.pid_alive(pid):
            return True
        time.sleep(0.05)
    return not measure.pid_alive(pid)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="test-harness-lib-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ====================================================================== Subject
class SubjectDeliveryTests(TmpCase):
    def test_missing_delivery_defaults(self):
        s = Subject(make_subject(self.tmp / "s", "exit 0\n"))
        self.assertEqual(s.kind, "cli")
        self.assertEqual(s.run_script, "scripts/run.sh")
        self.assertIn("not found", s.delivery_error)
        self.assertEqual(Subject(self.tmp / "s", kind="http").kind, "http")

    def test_invalid_delivery_tolerated(self):
        s = Subject(make_subject(self.tmp / "s", "exit 0\n", delivery="{not json"), kind="http")
        self.assertEqual(s.kind, "http")
        self.assertIsNotNone(s.delivery_error)
        self.assertEqual(s.run(["x"]).returncode, 0)

    def test_delivery_kind_and_http_config(self):
        s = Subject(make_subject(self.tmp / "s", "exit 0\n", delivery={
            "kind": "http", "run": "scripts/run.sh",
            "http": {"port_env": "APP_PORT", "healthcheck_path": "ready"}}), kind="cli")
        self.assertEqual((s.kind, s.port_env, s.healthcheck_path), ("http", "APP_PORT", "/ready"))
        s2 = Subject(make_subject(self.tmp / "t", "exit 0\n", delivery={"kind": "http", "http": {"healthcheck_path": None}}))
        self.assertIsNone(s2.healthcheck_path)
        self.assertEqual(s2.port_env, "PORT")

    def test_bad_run_path_falls_back_to_default(self):
        s = Subject(make_subject(self.tmp / "s", "echo hi\n", delivery={"kind": "cli", "run": "scripts/nope.sh"}))
        self.assertEqual(s.run_script, "scripts/run.sh")
        self.assertEqual(s.run().stdout, "hi\n")


class SubjectRunTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.s = Subject(make_subject(self.tmp / "s", """\
            case "$1" in
              args) for a in "$@"; do printf '[%s]' "$a"; done; echo;;
              cat) cat;;
              exit) echo "to stderr" >&2; exit "$2";;
              bytes) printf 'ok\\377\\376end';;
              env) echo "${HB_VAR-unset}|${HB_GONE-unset}|$PWD|${PYTHONPATH-unset}";;
              mem) exec python3 -c "import time; b = bytearray(60_000_000); b[::4096] = b'x' * len(b[::4096]); time.sleep(0.4)";;
              hang) sleep 30 & echo $! > "$2"; sleep 30;;
              bg) sleep 30 & echo $! > "$2"; echo started;;
              spam) yes 0123456789;;
              sleep) sleep 0.1;;
            esac
            """))

    def test_exit_code_args_and_stderr(self):
        r = self.s.run(["exit", "3"])
        self.assertEqual((r.returncode, r.stdout, r.stderr, r.timed_out), (3, "", "to stderr\n", False))
        self.assertFalse(r.ok)
        r = self.s.run(["args", "a b", "", "ü", Path("/x y")])
        self.assertEqual(r.stdout, "[args][a b][][ü][/x y]\n")
        self.assertTrue(r.ok)
        self.assertGreater(r.duration_s, 0)
        self.assertEqual(self.s.run("args 'q r' s").stdout, "[args][q r][s]\n")  # str → shlex

    def test_stdin_forms(self):
        self.assertEqual(self.s.run(["cat"]).stdout, "")                       # None → empty stdin
        self.assertEqual(self.s.run(["cat"], stdin=b"raw\x00bytes").stdout_bytes, b"raw\x00bytes")
        self.assertEqual(self.s.run(["cat"], stdin="text é").stdout, "text é")
        f = self.tmp / "in.bin"
        f.write_bytes(b"from file\n" * 1000)
        self.assertEqual(self.s.run(["cat"], stdin=f).stdout_bytes, f.read_bytes())       # path-like
        with open(f, "rb") as fh:
            self.assertEqual(self.s.run(["cat"], stdin=fh).stdout_bytes, f.read_bytes())  # file object
        big = os.urandom(3 * 1024 * 1024)
        self.assertEqual(self.s.run(["cat"], stdin=big).stdout_bytes, big)                # > pipe buffer

    def test_output_decoding(self):
        r = self.s.run(["bytes"])
        self.assertEqual(r.stdout_bytes, b"ok\xff\xfeend")
        self.assertEqual(r.stdout, "ok\ufffd\ufffdend")

    def test_env_cwd_and_pythonpath_hygiene(self):
        old = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = os.pathsep.join([str(LIB_PARENT), "/keep/me"])
        os.environ["HB_GONE"] = "present"
        try:
            r = self.s.run(["env"], env={"HB_VAR": "v1", "HB_GONE": None})
            work = self.tmp / "work"
            work.mkdir()
            r2 = self.s.run(["env"], cwd=work)
        finally:
            os.environ.pop("HB_GONE", None)
            if old is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = old
        var, gone, pwd, pp = r.stdout.strip().split("|")
        self.assertEqual((var, gone), ("v1", "unset"))
        self.assertEqual(Path(pwd).resolve(), (self.tmp / "s").resolve())      # default cwd = subject dir
        self.assertEqual(pp, "/keep/me")                                        # harness dir stripped
        self.assertEqual(Path(r2.stdout.strip().split("|")[2]).resolve(), (self.tmp / "work").resolve())

    def test_timeout_kills_whole_process_tree(self):
        pidfile = self.tmp / "child.pid"
        t0 = time.monotonic()
        r = self.s.run(["hang", pidfile], timeout=1)
        self.assertTrue(r.timed_out)
        self.assertEqual(r.returncode, -9)
        self.assertLess(time.monotonic() - t0, 8)
        self.assertTrue(wait_dead(int(pidfile.read_text())), "background child survived the timeout")

    def test_background_stragglers_killed_after_exit(self):
        pidfile = self.tmp / "bg.pid"
        t0 = time.monotonic()
        r = self.s.run(["bg", pidfile], timeout=20)
        self.assertEqual((r.returncode, r.stdout, r.timed_out), (0, "started\n", False))
        self.assertLess(time.monotonic() - t0, 8, "run() waited for a background child holding stdout")
        self.assertTrue(wait_dead(int(pidfile.read_text())))

    def test_peak_rss_measured(self):
        r = self.s.run(["mem"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreater(r.peak_rss_kb, 50_000)
        small = self.s.run(["sleep"])
        self.assertGreater(small.peak_rss_kb, 0)
        self.assertLess(small.peak_rss_kb, r.peak_rss_kb)

    def test_output_cap(self):
        r = self.s.run(["spam"], timeout=1.5, max_output=10_000)
        self.assertTrue(r.timed_out)
        self.assertTrue(r.output_truncated)
        self.assertEqual(len(r.stdout_bytes), 10_000)

    def test_missing_run_script(self):
        (self.tmp / "empty").mkdir()
        r = Subject(self.tmp / "empty").run(["x"])
        self.assertEqual(r.returncode, 127)
        self.assertFalse(r.timed_out)

    def test_crashed_property(self):
        s = Subject(make_subject(self.tmp / "c", "kill -SEGV $$\n"))
        r = s.run()
        self.assertTrue(r.crashed, r.describe())
        with self.assertRaises(AssertionError):
            harness_lib.expect_no_crash(r)


# ====================================================================== server
class ServerTests(TmpCase):
    echo = FIXTURES / "http_echo"

    def test_lifecycle_requests_and_teardown(self):
        s = Subject(self.echo)
        self.assertEqual(s.kind, "http")
        with s.server(timeout=30) as srv:
            self.assertTrue(srv.alive())
            self.assertTrue(srv.base_url.startswith("http://127.0.0.1:"))
            r = srv.request("POST", "/echo", json={"a": [1, "é"]})
            self.assertEqual((r.status, r.json()), (200, {"a": [1, "é"]}))
            self.assertEqual(r.headers.get("x-echo"), "yes")                  # lower-case keys
            self.assertIn("content-type", r.headers)
            self.assertEqual(srv.request("GET", "/nope").status, 404)           # no raise on 4xx
            self.assertEqual(srv.get("/status/503").status, 503)                # no raise on 5xx
            bad = srv.post("/echo", body=b"{broken")
            self.assertEqual(bad.status, 400)
            self.assertEqual(srv.post("/echo", body='{"s": 1}', headers={"Content-Type": "application/json"}).json(),
                             {"s": 1})
            with self.assertRaises(AssertionError):
                harness_lib.HttpResult(200, {}, b"not json", 0.0).json()
            self.assertGreater(srv.peak_rss_kb(), 0)
            self.assertGreater(srv.rss_kb(), 0)
            self.assertIn("listening", srv.logs())
            pid = srv.pid
        self.assertFalse(srv.alive())
        self.assertTrue(srv.shutdown["graceful"])
        self.assertTrue(wait_dead(pid))
        after = srv.request("GET", "/health", timeout=2)
        self.assertEqual(after.status, 0)
        self.assertTrue(after.error)

    def test_start_failure_reports_stderr(self):
        with self.assertRaises(ServerStartError) as cm:
            with Subject(self.echo).server(timeout=20, env={"ECHO_FAIL_START": "1"}):
                pass
        self.assertIsInstance(cm.exception, AssertionError)
        self.assertIn("boom", str(cm.exception))
        self.assertIn("exited with code 3", str(cm.exception))

    def test_unhealthy_server_times_out_and_is_killed(self):
        t0 = time.monotonic()
        with self.assertRaises(ServerStartError) as cm:
            with Subject(self.echo).server(timeout=1.0, env={"ECHO_UNHEALTHY": "1"}):
                pass
        self.assertIn("503", str(cm.exception))
        self.assertLess(time.monotonic() - t0, 6)
        self.assertEqual(harness_lib.subject._live_servers, set())

    def test_tcp_readiness_without_healthcheck(self):
        sub = self.tmp / "echo"
        shutil.copytree(self.echo, sub)
        d = json.loads((sub / "delivery.json").read_text())
        d["http"] = {"port_env": "APP_PORT", "healthcheck_path": None}
        (sub / "delivery.json").write_text(json.dumps(d))
        with Subject(sub).server(timeout=30, env={"ECHO_UNHEALTHY": "1"}) as srv:
            self.assertEqual(srv.get("/health").status, 503)      # ready by TCP even though unhealthy
            self.assertEqual(srv.get("/status/201").status, 201)  # custom port_env honoured

    def test_teardown_kills_children_and_escalates(self):
        pidfile = self.tmp / "child.pid"
        with Subject(self.echo).server(timeout=30, stop_grace_s=0.5,
                                       env={"ECHO_IGNORE_SIGTERM": "1", "ECHO_CHILD_PIDFILE": str(pidfile)}) as srv:
            child = int(pidfile.read_text())
            self.assertTrue(measure.pid_alive(child))
        self.assertFalse(srv.shutdown["graceful"])               # SIGTERM ignored → SIGKILL
        self.assertTrue(wait_dead(srv.pid))
        self.assertTrue(wait_dead(child), "server child survived teardown")

    def test_explicit_stop_reports_shutdown(self):
        with Subject(self.echo).server(timeout=30) as srv:
            info = srv.stop()
            self.assertTrue(info["graceful"])
            self.assertFalse(srv.alive())
        self.assertIs(srv.stop(), srv.shutdown)                  # idempotent


# ====================================================================== runner
RUNNER_MODULE_A = '''
import os
import time
from harness_lib import test, skip, expect_exit
from _helper import helper_value

@test("a.pass", requirements=["FR-1"], tags=["functional"])
def _(ctx):
    assert ctx.tmpdir.is_dir()
    if os.environ.get("HB_TMPDIR_RECORD"):
        with open(os.environ["HB_TMPDIR_RECORD"], "w") as f:
            f.write(str(ctx.tmpdir))
    ctx.write("x/y.txt", "data")
    ctx.log("hello from a.pass")
    assert helper_value() == 42
    expect_exit(ctx.run(["ok"]), 0)

@test("a.fail_message", requirements="FR-2", tags=["edge_case"])
def _(ctx):
    assert 1 == 2, "one is not two"

@test("a.fail_bare", requirements=["FR-2"])
def _(ctx):
    x = 3
    assert x == 4

@test("a.fail_long", requirements=["FR-2"])
def _(ctx):
    raise AssertionError("L" * 6000)

@test("a.error", requirements=["FR-3"], tags=["robustness"])
def _(ctx):
    {}["missing"]

@test("a.skip", tags=["functional"])
def _(ctx):
    skip("not applicable here")

@test("a.timeout", timeout=0.5)
def _(ctx):
    time.sleep(3)

@test("a.no_ctx")
def _():
    pass
'''

RUNNER_MODULE_C = '''
import os
from harness_lib import test

@test("a.pass")
def _(ctx):
    pass

@test("c.subject_hang", timeout=1.0)
def _(ctx):
    ctx.run(["hang", os.environ["HB_HANG_PIDFILE"]], timeout=30)
'''


class RunnerTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.mdir = self.tmp / "tests"
        self.mdir.mkdir()
        (self.mdir / "_helper.py").write_text("def helper_value():\n    return 42\n")
        (self.mdir / "test_a.py").write_text(RUNNER_MODULE_A)
        (self.mdir / "test_b_broken.py").write_text("from harness_lib import test\n\ndef broken(:\n")
        (self.mdir / "z_more.py").write_text(RUNNER_MODULE_C)
        (self.mdir / "notes.txt").write_text("ignored")
        self.subject = make_subject(self.tmp / "subj", """\
            case "$1" in
              ok) echo ok;;
              hang) sleep 60 & echo $! > "$2"; sleep 60;;
            esac
            """)

    def test_statuses_and_acceptance_shape(self):
        out = self.tmp / "out"
        os.environ["HB_HANG_PIDFILE"] = str(self.tmp / "hang.pid")
        os.environ["HB_TMPDIR_RECORD"] = str(self.tmp / "tmpdir.txt")
        try:
            res = run_tests(out, self.mdir, self.subject)
        finally:
            os.environ.pop("HB_HANG_PIDFILE", None)
            os.environ.pop("HB_TMPDIR_RECORD", None)
        doc = json.loads((out / "acceptance.json").read_text())
        self.assertEqual(doc, res)
        self.assertEqual(set(doc), ACCEPTANCE_KEYS)
        self.assertEqual(doc["schema_version"], "1.0")
        by_id = {t["id"]: t for t in doc["tests"]}
        for t in doc["tests"]:
            self.assertEqual(set(t), TEST_KEYS)
            self.assertLessEqual(len(t["message"]), 2100)
        status = {k: v["status"] for k, v in by_id.items()}
        self.assertEqual(status, {
            "import:test_b_broken": "errored",
            "a.pass": "passed", "a.fail_message": "failed", "a.fail_bare": "failed", "a.fail_long": "failed",
            "a.error": "errored", "a.skip": "skipped", "a.timeout": "errored", "a.no_ctx": "passed",
            "a.pass~dup2": "errored", "c.subject_hang": "errored",
        })
        self.assertEqual([t["id"] for t in doc["tests"]], [          # import errors first, then sorted modules
            "import:test_b_broken", "a.pass", "a.fail_message", "a.fail_bare", "a.fail_long", "a.error",
            "a.skip", "a.timeout", "a.no_ctx", "a.pass~dup2", "c.subject_hang"])
        self.assertEqual((doc["total"], doc["passed"], doc["failed"], doc["errored"], doc["skipped"]), (11, 2, 3, 5, 1))
        self.assertEqual(by_id["a.fail_message"]["requirements"], ["FR-2"])
        self.assertEqual(by_id["a.fail_message"]["tags"], ["edge_case"])
        self.assertIn("one is not two", by_id["a.fail_message"]["message"])
        self.assertIn("assert x == 4", by_id["a.fail_bare"]["message"])
        self.assertIn("KeyError", by_id["a.error"]["message"])
        self.assertIn("not applicable", by_id["a.skip"]["message"])
        self.assertIn("timed out", by_id["a.timeout"]["message"])
        self.assertIn("SyntaxError", by_id["import:test_b_broken"]["message"])
        self.assertIn("duplicate", by_id["a.pass~dup2"]["message"])
        self.assertLess(by_id["a.timeout"]["duration_s"], 2.5)
        self.assertEqual(by_id["a.pass"]["message"], "")
        log = (out / "acceptance.log").read_text()
        self.assertIn("hello from a.pass", log)
        self.assertIn("watchdog", by_id["c.subject_hang"]["message"])
        # the watchdog killed the subject process the hung test left running
        self.assertTrue(wait_dead(int((self.tmp / "hang.pid").read_text())))
        # per-test tmpdir was cleaned up; helper module and tests dir forgotten afterwards
        self.assertFalse(Path((self.tmp / "tmpdir.txt").read_text()).exists())
        self.assertNotIn("_helper", sys.modules)
        self.assertNotIn(str(self.mdir.resolve()), sys.path)

    def test_filters_and_empty_dir(self):
        out = self.tmp / "out"
        res = run_tests(out, self.mdir, self.subject, pattern="a.fail_*")
        ids = {t["id"] for t in res["tests"]}
        self.assertEqual(ids, {"import:test_b_broken", "a.fail_message", "a.fail_bare", "a.fail_long"})
        res = run_tests(out, self.mdir, self.subject, tags=["robustness"])
        self.assertEqual({t["id"] for t in res["tests"]} - {"import:test_b_broken"}, {"a.error"})
        empty = self.tmp / "none"
        empty.mkdir()
        res = run_tests(self.tmp / "out2", empty, self.subject)
        self.assertEqual((res["total"], res["errored"], res["tests"][0]["id"]), (1, 1, "discovery"))
        res = run_tests(self.tmp / "out3", self.tmp / "missing-dir", self.tmp / "missing-subject")
        self.assertTrue((self.tmp / "out3" / "acceptance.json").is_file())

    def _cli(self, *args, timeout=60):
        env = dict(os.environ, PYTHONPATH=str(LIB_PARENT))
        return subprocess.run([sys.executable, "-B", "-m", "harness_lib.runner", *map(str, args)],
                              capture_output=True, text=True, env=env, timeout=timeout, cwd=str(self.tmp))

    def test_cli_list_and_run(self):
        r = self._cli("--tests", self.mdir, "--list")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)             # import error + duplicate → self-check fails
        self.assertIn("a.fail_bare", r.stdout)
        self.assertIn("IMPORT ERROR", r.stderr)
        (self.mdir / "test_b_broken.py").unlink()
        (self.mdir / "z_more.py").unlink()
        r = self._cli("--tests", self.mdir, "--list")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("requirements covered: FR-1, FR-2, FR-3", r.stdout)
        self.assertNotIn("RuntimeWarning", r.stderr)
        r = self._cli("--subject", "subj", "--tests", "tests", "--out", "cli_out", "-k", "a.pass")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads((self.tmp / "cli_out" / "acceptance.json").read_text())
        self.assertEqual([(t["id"], t["status"]) for t in doc["tests"]], [("a.pass", "passed")])


# ====================================================================== perf
class PerfTests(TmpCase):
    def test_metric_and_write_perf(self):
        m = perf.metric("x", 3, "s", "lower", "performance", "d")
        self.assertEqual(m, {"name": "x", "value": 3.0, "unit": "s", "better": "lower", "kind": "performance",
                             "description": "d"})
        self.assertEqual(perf.metric("y", None, "MB", "lower", "resource")["error"], "not measured")
        nan = perf.metric("z", float("nan"), "MB", "higher", "resource")
        self.assertIsNone(nan["value"])
        self.assertIn("invalid", nan["error"])
        with self.assertRaises(ValueError):
            perf.metric("bad", 1, "s", "faster", "performance")
        with self.assertRaises(ValueError):
            perf.metric("bad", 1, "s", "lower", "speed")
        path = perf.write_perf(self.tmp / "o", [m, perf.metric("n", None, "s", "lower", "performance", error="boom")],
                               notes="hello")
        doc = json.loads(path.read_text())
        self.assertEqual(set(doc), {"schema_version", "metrics", "notes"})
        self.assertEqual((doc["schema_version"], doc["notes"]), ("1.0", "hello"))
        self.assertEqual(doc["metrics"][1], {"name": "n", "value": None, "unit": "s", "better": "lower",
                                             "kind": "performance", "description": "", "error": "boom"})
        self.assertEqual(perf.percentile([1, 2, 3, 4], 50), 2)
        self.assertEqual(perf.percentile([1, 2, 3, 4], 99), 4)
        self.assertIsNone(perf.percentile([], 50))

    def test_time_cli(self):
        s = Subject(make_subject(self.tmp / "s", """\
            case "$1" in
              cat) cat;;
              fail) echo nope >&2; exit 4;;
              slow) sleep 0.3;;
            esac
            """))
        f = self.tmp / "in.txt"
        f.write_bytes(b"x" * 1000)
        t = perf.time_cli(s, ["cat"], stdin=f, repeats=3, validate=lambda r: None if len(r.stdout_bytes) == 1000 else "len")
        self.assertTrue(t["ok"], t)
        self.assertEqual(len(t["wall_s_all"]), 3)
        self.assertGreater(t["wall_s"], 0)
        self.assertGreater(t["peak_rss_kb"], 0)
        self.assertIsNone(t["error"])
        bad = perf.time_cli(s, ["fail"], repeats=3)
        self.assertFalse(bad["ok"])
        self.assertIsNone(bad["wall_s"])
        self.assertIn("code 4", bad["error"])
        wrong = perf.time_cli(s, ["cat"], stdin=b"abc", validate=lambda r: "wrong output")
        self.assertFalse(wrong["ok"])
        self.assertIn("wrong output", wrong["error"])
        to = perf.time_cli(s, ["slow"], repeats=3, timeout=0.1)
        self.assertFalse(to["ok"])
        self.assertIn("timed out", to["error"])
        budget = perf.time_cli(s, ["slow"], repeats=5, budget_s=0.1)
        self.assertEqual(budget["runs"], 1)
        self.assertTrue(budget["ok"])

    def test_http_load(self):
        with Subject(FIXTURES / "http_echo").server(timeout=30) as srv:
            res = perf.http_load(srv, "POST", "/echo", concurrency=3, duration_s=0.6, json=lambda i: {"i": i})
            self.assertGreater(res["requests"], 10)
            self.assertEqual(res["errors"], 0, res)
            for k in ("requests", "errors", "rps", "p50_ms", "p95_ms", "p99_ms"):
                self.assertIn(k, res)
            self.assertLessEqual(res["p50_ms"], res["p99_ms"])
            errs = perf.http_load(srv, "GET", "/status/500", concurrency=2, duration_s=0.3)
            self.assertEqual(errs["errors"], errs["requests"])
            self.assertEqual(errs["rps"], 0)
            self.assertIsNone(errs["p50_ms"])
            ok404 = perf.http_load(srv, "GET", "/missing", concurrency=1, duration_s=0.2, ok_status=[404])
            self.assertEqual(ok404["errors"], 0)

    def test_http_load_processes(self):
        """Several client processes: every index once, answers of all kinds, one clock."""
        s = Subject(make_subject(self.tmp, LOAD_SERVER, {"kind": "http"}))
        with mock.patch.dict(os.environ, {"HARNESS_LOAD_PROCESSES": "3"}), s.server(timeout=20) as srv:
            r = perf.http_load(srv, "GET", lambda i: f"/once/{i}", concurrency=7, duration_s=20, max_requests=300)
            self.assertEqual((r["requests"], r["errors"], r["processes"]), (300, 0, 3), r["error_samples"])
            for path in ("/chunked", "/close", "/empty"):
                r = perf.http_load(srv, "GET", path, concurrency=4, duration_s=20, max_requests=40)
                self.assertEqual((r["requests"], r["errors"]), (40, 0), (path, r["error_samples"]))
            r = perf.http_load(srv, "POST", "/echo", json=lambda i: {"i": i}, concurrency=12, duration_s=1, rate=100)
            self.assertEqual((r["requests"], r["errors"]), (100, 0), r["error_samples"])
            self.assertLess(r["duration_s"], 2)
            r = perf.http_load(srv, "GET", "/missing", concurrency=3, duration_s=20, max_requests=9)
            self.assertEqual((r["errors"], r["status_counts"]), (9, {"404": 9}))
        with mock.patch.dict(os.environ, {"HARNESS_LOAD_PROCESSES": ""}):
            self.assertTrue(1 <= perf.load_processes(16) <= 8)
            self.assertEqual(perf.load_processes(1), 1)

    def test_http_load_fixed_rate(self):
        """Open loop: the same number of requests whatever the server's speed, at the target rate."""
        with Subject(FIXTURES / "http_echo").server(timeout=30) as srv:
            res = perf.http_load(srv, "GET", "/missing", concurrency=4, duration_s=1.0, rate=50, ok_status=[404])
            self.assertEqual(res["rate"], 50)
            self.assertEqual(res["errors"], 0, res)
            self.assertTrue(45 <= res["requests"] <= 50, res)
            self.assertAlmostEqual(res["rps"], 50, delta=8)
            self.assertIsNone(perf.http_load(srv, "GET", "/missing", duration_s=0.1, ok_status=[404])["rate"])
            with self.assertRaises(ValueError):
                perf.http_load(srv, "GET", "/", rate=0)

    def test_generate_text_deterministic_and_exact(self):
        a = perf.generate_text(self.tmp / "a.txt", 1_500_000, vocab_size=2000, seed=7)
        b = perf.generate_text(self.tmp / "b.txt", 1_500_000, vocab_size=2000, seed=7)
        c = perf.generate_text(self.tmp / "c.txt", 1_500_000, vocab_size=2000, seed=8)
        sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()  # noqa: E731
        self.assertEqual(sha(a["path"]), sha(b["path"]))
        self.assertNotEqual(sha(a["path"]), sha(c["path"]))
        data = Path(a["path"]).read_bytes()
        self.assertEqual(len(data), 1_500_000)
        self.assertEqual(a["bytes"], 1_500_000)
        counts = Counter(m.lower().decode() for m in re.findall(rb"[A-Za-z0-9]+", data))
        self.assertEqual(counts, a["counts"])
        self.assertEqual(a["words"], sum(counts.values()))
        self.assertEqual(a["unique_words"], len(counts))
        self.assertTrue(any(w != w.lower() for w in re.findall(r"[A-Za-z]+", data[:20000].decode("utf-8", "replace"))))
        tiny = perf.generate_text(self.tmp / "t.txt", 100, vocab_size=10, seed=1)
        self.assertEqual(os.path.getsize(tiny["path"]), 100)

    def test_repeated_and_unique_generators(self):
        r = perf.write_repeated(self.tmp / "r.txt", 1_000_003, b"ab ")
        data = (self.tmp / "r.txt").read_bytes()
        self.assertEqual(len(data), 1_000_003)
        self.assertEqual(data.count(b"ab"), r["copies"])
        u = perf.generate_unique_words(self.tmp / "u.txt", 5000)
        words = (self.tmp / "u.txt").read_text().split()
        self.assertEqual((len(words), len(set(words)), u["words"]), (5000, 5000, 5000))
        self.assertTrue(all(re.fullmatch(r"[a-z]{7}", w) for w in words))

    def test_run_perf_main_always_writes(self):
        s = make_subject(self.tmp / "s", "echo hi\n")
        out = self.tmp / "out"

        def workload(p):
            p.declare("first", "s", "lower", "performance", "set before the crash")
            p.declare("second", "MB", "lower", "resource", "never set")
            t = perf.time_cli(p.subject, [], repeats=1)
            p.set("first", t["wall_s"])
            p.details["t"] = t
            raise RuntimeError("workload exploded")

        old = signal.getsignal(signal.SIGTERM)
        rc = perf.run_perf_main(workload, argv=[str(s), str(out)])
        self.assertEqual(rc, 0)
        self.assertEqual(signal.getsignal(signal.SIGTERM), old)
        doc = json.loads((out / "perf.json").read_text())
        names = [m["name"] for m in doc["metrics"]]
        self.assertEqual(names, ["first", "second"])
        self.assertIsNotNone(doc["metrics"][0]["value"])
        self.assertIsNone(doc["metrics"][1]["value"])
        self.assertIn("workload exploded", doc["metrics"][1]["error"])
        self.assertIn("workload exploded", doc["notes"])
        self.assertTrue((out / "perf_details.json").is_file())

        def returns_list(p):
            return [perf.metric("ret", 1.5, "x", "higher", "performance")]
        perf.run_perf_main(returns_list, argv=["--subject", str(s), "--out", str(self.tmp / "o2")])
        doc = json.loads((self.tmp / "o2" / "perf.json").read_text())
        self.assertEqual([m["value"] for m in doc["metrics"]], [1.5])


class ExpectTests(TmpCase):
    def test_helpers(self):
        s = Subject(make_subject(self.tmp / "s", 'printf "%s" "$1"; [ -n "$2" ] && echo "err line" >&2; exit ${3:-0}\n'))
        r = s.run(['{"a": 1}'])
        harness_lib.expect_ok(r)
        self.assertEqual(harness_lib.expect_json(r), {"a": 1})
        harness_lib.expect_stdout(r, '{"a": 1}')
        harness_lib.expect_stdout(r, b'{"a": 1}')
        with self.assertRaises(AssertionError) as cm:
            harness_lib.expect_stdout(r, '{"a": 2}')
        self.assertIn("-{\"a\": 2}", str(cm.exception))
        with self.assertRaises(AssertionError):
            harness_lib.expect_empty_stdout(r)
        with self.assertRaises(AssertionError) as cm:
            harness_lib.expect_exit(r, 2)
        self.assertIn("expected exit code 2, got exit code 0", str(cm.exception))
        harness_lib.expect_exit(r, [0, 1])
        e = s.run(["", "x", "2"])
        harness_lib.expect_exit(e, 2)
        harness_lib.expect_empty_stdout(e)
        harness_lib.expect_stderr_nonempty(e)
        harness_lib.expect_stderr_lines(e, 1)
        with self.assertRaises(AssertionError):
            harness_lib.expect_json(e)
        with self.assertRaises(AssertionError):
            harness_lib.expect_eq([1], [2], "lists")
        harness_lib.expect_no_crash(e)


if __name__ == "__main__":
    unittest.main()
