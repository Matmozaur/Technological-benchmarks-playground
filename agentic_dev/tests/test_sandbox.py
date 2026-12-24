"""sandbox.py: LocalSandbox execution, timeouts, streaming, logging; optional Docker smoke test."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_bench import config, sandbox  # noqa: E402
from agentic_bench.config import load_config  # noqa: E402
from agentic_bench.sandbox import (  # noqa: E402
    DockerSandbox, LocalSandbox, doctor, open_sandbox, sandbox_notes,
)

FAKE = Path(__file__).resolve().parent / "fake_claude.py"


def _local_cfg(*extra: str) -> dict:
    return load_config(overrides=['sandbox.mode="local"', "sandbox.local_allow_bypass=true", *extra])


class LocalSandboxTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="abench-sb-"))
        self.work = self.tmp / "work"
        self.log = self.tmp / "logs" / "sandbox.log"
        self.cfg = _local_cfg()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _sb(self, **kw) -> LocalSandbox:
        sb = open_sandbox(self.cfg, name="t/1 x", workdir=self.work, log_path=self.log, **kw)
        self.assertIsInstance(sb, LocalSandbox)
        return sb

    def test_exec_basics(self) -> None:
        with self._sb() as sb:
            self.assertTrue(self.work.is_dir())
            self.assertEqual(sb.mode, "local")
            r = sb.exec(["bash", "-c", "pwd; echo err >&2; exit 3"])
            self.assertEqual(r.returncode, 3)
            self.assertFalse(r.timed_out)
            self.assertEqual(r.stdout.strip(), str(self.work))
            self.assertIn("err", r.stderr)
            (self.work / "sub").mkdir()
            self.assertEqual(sb.exec(["pwd"], cwd="sub").stdout.strip(), str(self.work / "sub"))
            self.assertEqual(sb.sh("echo $((1+2))").stdout.strip(), "3")
            self.assertEqual(sb.path(self.work / "a" / "b"), str(self.work / "a" / "b"))
            self.assertEqual(sb.plugin_path("builder-toolkit"), str(config.PLUGINS_DIR / "builder-toolkit"))
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("$ bash -c", text)
        self.assertIn("err", text)
        self.assertIn("exit=3", text)

    def test_env_passing_and_stripping(self) -> None:
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x",
                                          "CLAUDE_CODE_OAUTH_TOKEN": "tok", "ABENCH_HOST_VAR": "h"}):
            with self._sb() as sb:
                r = sb.sh('echo "$FOO|${CLAUDECODE:-}|${CLAUDE_CODE_SESSION_ID:-}|'
                          '${CLAUDE_CODE_OAUTH_TOKEN:-}|$ABENCH_HOST_VAR"', env={"FOO": "bar"})
        self.assertEqual(r.stdout.strip(), "bar|||tok|h")
        self.assertNotIn("tok", self.log.read_text(encoding="utf-8"), "env values never reach the log")

    def test_stdout_streaming(self) -> None:
        lines: list[str] = []
        with self._sb() as sb:
            r = sb.exec([sys.executable, "-c", "import sys\nfor i in range(5): print('line', i, flush=True)"],
                        on_stdout_line=lines.append)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(lines, [f"line {i}" for i in range(5)])
        self.assertEqual(r.stdout, "")

    def test_consumer_exception_does_not_hang(self) -> None:
        def boom(_line: str) -> None:
            raise ValueError("consumer bug")
        with self._sb() as sb:
            r = sb.exec(["bash", "-c", "seq 1 1000"], on_stdout_line=boom, timeout_s=30)
        self.assertEqual(r.returncode, 0)
        self.assertIn("consumer bug", r.stderr)

    def test_stdout_tail_is_bounded(self) -> None:
        with self._sb() as sb:
            r = sb.exec([sys.executable, "-c",
                         "import sys\nfor i in range(30000): sys.stdout.write('x' * 99 + '\\n')\nprint('END')"])
        self.assertLessEqual(len(r.stdout), sandbox.STDOUT_TAIL_BYTES + 200)
        self.assertTrue(r.stdout.rstrip().endswith("END"))

    def test_timeout(self) -> None:
        with self._sb() as sb:
            t0 = time.monotonic()
            r = sb.exec(["bash", "-c", "sleep 30; echo never"], timeout_s=1)
        self.assertTrue(r.timed_out)
        self.assertNotEqual(r.returncode, 0)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertNotIn("never", r.stdout)
        self.assertIn("TIMED OUT", self.log.read_text(encoding="utf-8"))

    def test_timeout_kills_children(self) -> None:
        marker = self.work / "child-survived"
        with self._sb() as sb:
            r = sb.sh(f"(sleep 3; touch {marker}) & sleep 30", timeout_s=1)
        self.assertTrue(r.timed_out)
        time.sleep(3.5)
        self.assertFalse(marker.exists(), "the whole process group is killed on timeout")

    def test_host_backstop_without_timeout_binary(self) -> None:
        with mock.patch.object(sandbox, "_timeout_bin", return_value=None), \
                mock.patch.object(LocalSandbox, "host_grace_s", 0.0), \
                mock.patch.object(sandbox, "KILL_AFTER_S", 0):
            with self._sb() as sb:
                t0 = time.monotonic()
                r = sb.exec(["bash", "-c", "sleep 30"], timeout_s=1)
        self.assertTrue(r.timed_out)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIn("killed by the host", r.stderr)

    def test_as_root_ignored_and_setup_skipped(self) -> None:
        with self._sb(tech_setup="apt-get install -y nothing") as sb:
            r = sb.exec(["id", "-u"], as_root=True)
        self.assertEqual(r.stdout.strip(), str(os.getuid()))
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("as_root ignored", text)
        self.assertIn("setup NOT run", text)

    def test_missing_binary(self) -> None:
        with self._sb() as sb:
            r = sb.exec(["/nonexistent/binary-xyz"])
        self.assertEqual(r.returncode, 127)

    def test_unknown_mode(self) -> None:
        with self.assertRaises(ValueError):
            open_sandbox(load_config(overrides=['sandbox.mode="vm"']), name="x", workdir=self.work,
                         log_path=self.log)

    def test_remove_tree_readonly(self) -> None:
        d = self.tmp / "ro"
        (d / "sub").mkdir(parents=True)
        (d / "sub" / "f").write_text("x")
        os.chmod(d / "sub" / "f", 0o400)
        os.chmod(d / "sub", 0o500)
        sandbox.remove_tree(self.cfg, d)
        self.assertFalse(d.exists())
        sandbox.remove_tree(self.cfg, d)            # missing: no-op


class NotesAndDoctorTest(unittest.TestCase):
    def test_notes(self) -> None:
        docker = sandbox_notes("docker")
        for needle in ("Ubuntu 24.04", "agent", "sudo", "/work", "Network"):
            self.assertIn(needle, docker)
        local = sandbox_notes("local")
        for needle in ("developer's machine", "current working directory", "sudo"):
            self.assertIn(needle, local)
        with self.assertRaises(ValueError):
            sandbox_notes("vm")

    def test_doctor_local(self) -> None:
        cfg = _local_cfg(f'claude.bin="{FAKE}"')
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-secret-value"}):
            checks = doctor(cfg, "local")
        names = {n: (ok, d) for n, ok, d in checks}
        self.assertTrue(names["claude CLI"][0], names["claude CLI"])
        self.assertIn("fake", names["claude CLI"][1])
        self.assertTrue(names["sandbox.local_allow_bypass"][0])
        self.assertTrue(names["credentials"][0])
        self.assertTrue(names["git on host"][0])
        self.assertNotIn("sk-secret-value", repr(checks))

        refused = {n: ok for n, ok, _ in doctor(load_config(overrides=[
            'sandbox.mode="local"', 'claude.bin="/nonexistent/claude"']), "local")}
        self.assertFalse(refused["sandbox.local_allow_bypass"])
        self.assertFalse(refused["claude CLI"])

    def test_doctor_unknown_mode(self) -> None:
        self.assertIn(("sandbox.mode", False), [(n, ok) for n, ok, _ in doctor(_local_cfg(), "vm")])


def _docker_image_available(image: str) -> bool:
    try:
        if subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode != 0:
            return False
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class DockerSandboxArgsTest(unittest.TestCase):
    """Command construction only; no docker needed."""

    def test_exec_command_line(self) -> None:
        cfg = load_config(overrides=['sandbox.pass_env=["ABENCH_SECRET", "ABENCH_UNSET"]'])
        tmp = Path(tempfile.mkdtemp(prefix="abench-dsb-"))
        try:
            sb = DockerSandbox(cfg, name="abench run/1 build go!", workdir=tmp, log_path=tmp / "log")
            self.assertEqual(sb.name, "abench-run-1-build-go")
            with mock.patch.dict(os.environ, {"ABENCH_SECRET": "s3cret"}):
                full, client_env = sb._command(["claude", "-p", "hi"], env={"A": "1"}, timeout_s=90,
                                               as_root=False, cwd="sub")
            self.assertEqual(full[:7], ["docker", "exec", "-i", "-u", "agent", "-w", "/work/sub"])
            self.assertIn("ABENCH_SECRET", full)
            self.assertNotIn("s3cret", " ".join(full), "secret values never appear in argv")
            self.assertNotIn("ABENCH_UNSET", full)
            self.assertIn("A=1", full)
            i = full.index(sb.name)
            self.assertEqual(full[i + 1:], ["timeout", "-k", "15s", "90s", "claude", "-p", "hi"])
            self.assertEqual(client_env["ABENCH_SECRET"], "s3cret")
            root, _ = sb._command(["id"], env={}, timeout_s=None, as_root=True, cwd=None)
            self.assertEqual(root[3:7], ["-u", "root", "-w", "/work"])
            self.assertEqual(root[-2:], [sb.name, "id"])
            self.assertEqual(sb.path(tmp / "x" / "y.json"), "/work/x/y.json")
            self.assertEqual(sb.path(tmp), "/work")
            with self.assertRaises(ValueError):
                sb.path(Path("/etc/passwd"))
            self.assertEqual(sb.plugin_path("qa-toolkit"), "/opt/agentic-bench/plugins/qa-toolkit")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# Any image with bash, coreutils and a non-root user `agent` works (override for quick checks).
DOCKER_TEST_IMAGE = os.environ.get("ABENCH_TEST_DOCKER_IMAGE", "agentic-bench:latest")


@unittest.skipUnless(_docker_image_available(DOCKER_TEST_IMAGE), f"docker or {DOCKER_TEST_IMAGE} unavailable")
class DockerSandboxSmokeTest(unittest.TestCase):
    def test_echo(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="abench-docker-"))
        try:
            cfg = load_config(overrides=["sandbox.cpus=1", 'sandbox.memory="1g"',
                                         f'sandbox.image="{DOCKER_TEST_IMAGE}"'])
            with open_sandbox(cfg, name=f"abench-test-{os.getpid()}", workdir=tmp / "w",
                              log_path=tmp / "sandbox.log", tech_setup="echo setup-ran > /tmp/setup") as sb:
                self.assertIsInstance(sb, DockerSandbox)
                r = sb.exec(["bash", "-c", "echo hello; whoami; pwd; cat /tmp/setup; touch /work/f"])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.split(), ["hello", "agent", "/work", "setup-ran"])
                self.assertEqual(sb.exec(["whoami"], as_root=True).stdout.strip(), "root")
                t = sb.exec(["sleep", "30"], timeout_s=1)
                self.assertTrue(t.timed_out)
                sb.exec(["touch", "/work/rootfile"], as_root=True)
            self.assertEqual((tmp / "w" / "f").stat().st_uid, os.getuid())
            self.assertEqual((tmp / "w" / "rootfile").stat().st_uid, os.getuid(), "chowned back on close")
            ps = subprocess.run(["docker", "ps", "-a", "-q", "-f", f"name=abench-test-{os.getpid()}"],
                                capture_output=True, text=True)
            self.assertEqual(ps.stdout.strip(), "", "container removed on exit")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
