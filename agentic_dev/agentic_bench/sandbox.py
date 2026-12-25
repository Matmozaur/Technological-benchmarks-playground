"""Execution sandboxes (docs/ARCHITECTURE.md §4.2).

* `DockerSandbox` — one long-lived container per job (`docker run -d ... sleep
  infinity`), commands via `docker exec` as the image's non-root user `agent`;
  the job's host work dir is bind-mounted at /work, the plugins dir read-only
  at /opt/agentic-bench/plugins.
* `LocalSandbox` — runs directly on the host (opt-in, see
  `sandbox.local_allow_bypass`).

Both enforce timeouts twice: coreutils `timeout -k 15s <N>s` wraps the command
(inside the container / on the host), and the host kills the client process
group if it still overruns. stderr of every command is appended to the job's
log file with a header line.

Optional config keys (not in config.toml; defaults in brackets):
`sandbox.user` [agent] — container user for normal commands;
`sandbox.remap_uid` [true] — if the container user's uid/gid differ from the
host user's, remap them at container start so files in the bind mount stay
owned by the host user.
"""
from __future__ import annotations

import atexit
import collections
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config, util
from .config import get

STDOUT_TAIL_BYTES = 1_000_000
STDERR_TAIL_BYTES = 200_000
KILL_AFTER_S = 15                      # `timeout -k` grace between TERM and KILL
CREDENTIAL_VARS = (
    "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "AWS_BEARER_TOKEN_BEDROCK",
)
# Host variables starting with CLAUDE that are deliberate user configuration and
# may reach local-mode sessions. Every other CLAUDE* variable is per-session
# state of an operator's own Claude Code session (CLAUDECODE, CLAUDE_CODE_SESSION_ID,
# CLAUDE_EFFORT, ...) and is stripped so benchmark sessions never inherit it.
LOCAL_CLAUDE_ENV_ALLOW = {
    "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_SKIP_BEDROCK_AUTH", "CLAUDE_CODE_SKIP_VERTEX_AUTH",
    "CLAUDE_CONFIG_DIR",
}

_log_lock = threading.Lock()


@dataclass
class ExecResult:
    returncode: int
    timed_out: bool
    duration_s: float
    stdout: str
    stderr: str


class _Tail:
    """Keeps the last `limit` bytes of a text stream."""

    def __init__(self, limit: int):
        self.limit = limit
        self.parts: collections.deque[str] = collections.deque()
        self.size = 0
        self.dropped = False

    def add(self, text: str) -> None:
        self.parts.append(text)
        self.size += len(text)
        while self.size > self.limit and len(self.parts) > 1:
            self.size -= len(self.parts.popleft())
            self.dropped = True
        if self.size > self.limit:                      # one huge part
            only = self.parts.pop()
            self.parts.append(only[-self.limit:])
            self.size = self.limit
            self.dropped = True

    def text(self) -> str:
        return "".join(self.parts)


def _summarize_argv(argv: list[str], limit: int = 300) -> str:
    out = []
    for a in argv:
        a = str(a)
        if len(a) > limit:
            a = a[:limit] + f"...(+{len(a) - limit} chars)"
        out.append(a)
    return shlex.join(out)


def _timeout_bin() -> str | None:
    return shutil.which("timeout") or shutil.which("gtimeout")


def _timeout_prefix(binary: str, timeout_s: float) -> list[str]:
    return [binary, "-k", f"{KILL_AFTER_S}s", f"{max(1, math.ceil(timeout_s))}s"]


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def _sanitize_name(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_.-]+", "-", name).strip("-.")
    if not s or not s[0].isalnum():
        s = "abench-" + s
    return s[:200]


# ============================================================================ base
class Sandbox:
    """Base class. Use as a context manager; `exec()` also starts it lazily."""

    mode: str = "base"
    # Host-side backstop: kill the client this long after the inner timeout's
    # TERM+KILL window should have ended.
    host_grace_s: float = 30.0

    def __init__(self, cfg: dict, *, name: str, workdir: Path, log_path: Path, tech_setup: str = ""):
        self.cfg = cfg
        self.name = _sanitize_name(name)
        self.workdir = Path(workdir).expanduser().resolve()
        self.log_path = Path(log_path)
        self.tech_setup = tech_setup or ""
        self._started = False
        self._closed = False

    # --------------------------------------------------------------- lifecycle
    def __enter__(self) -> "Sandbox":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def start(self) -> None:
        if self._started:
            return
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._started = True
        self._closed = False
        try:
            self._start()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if not self._started or self._closed:
            return
        self._closed = True
        try:
            self._close()
        except Exception as e:  # cleanup must never mask the job's own error
            self.log(f"sandbox close failed: {e!r}")

    def _start(self) -> None:  # pragma: no cover - overridden
        pass

    def _close(self) -> None:  # pragma: no cover - overridden
        pass

    # ----------------------------------------------------------------- helpers
    def log(self, message: str) -> None:
        with _log_lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(f"[{util.now_iso()}] [{self.mode}:{self.name}] {message}\n")

    def path(self, host_path: Path) -> str:
        raise NotImplementedError

    def sh(self, script: str, **kw) -> ExecResult:
        return self.exec(["bash", "-lc", script], **kw)

    def exec(self, argv: list[str], *, env: dict | None = None, timeout_s: float | None = None,
             as_root: bool = False, cwd: str | None = None,
             on_stdout_line: Callable[[str], None] | None = None,
             log_stdout: bool = False) -> ExecResult:
        """Run `argv` in the sandbox. `log_stdout` also copies stdout into the log."""
        if self._closed:
            raise RuntimeError(f"sandbox {self.name} is closed")
        self.start()
        full, client_env = self._command(list(map(str, argv)), env=env or {}, timeout_s=timeout_s,
                                         as_root=as_root, cwd=cwd)
        header = (f"$ {_summarize_argv(list(map(str, argv)))}"
                  f"  [cwd={cwd or '.'}{' root' if as_root else ''}"
                  f"{f' timeout={timeout_s:g}s' if timeout_s else ''}"
                  f"{' env=' + ','.join(sorted(env)) if env else ''}]")
        self.log(header)
        res = self._run(full, client_env, timeout_s=timeout_s, on_stdout_line=on_stdout_line,
                        local_cwd=self._local_cwd(cwd))
        body = ""
        if log_stdout and res.stdout:
            body += res.stdout if res.stdout.endswith("\n") else res.stdout + "\n"
        if res.stderr:
            body += res.stderr if res.stderr.endswith("\n") else res.stderr + "\n"
        with _log_lock:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(body)
                f.write(f"[{util.now_iso()}] [{self.mode}:{self.name}] -> exit={res.returncode}"
                        f"{' TIMED OUT' if res.timed_out else ''} in {res.duration_s:.1f}s\n")
        return res

    # Subclasses build the concrete command line.
    def _command(self, argv, *, env, timeout_s, as_root, cwd) -> tuple[list[str], dict]:
        raise NotImplementedError

    def _local_cwd(self, cwd: str | None) -> str | None:
        return None

    def _after_host_kill(self) -> None:
        pass

    # ------------------------------------------------------------- execution
    def _run(self, full: list[str], client_env: dict, *, timeout_s: float | None,
             on_stdout_line: Callable[[str], None] | None, local_cwd: str | None) -> ExecResult:
        out_tail, err_tail = _Tail(STDOUT_TAIL_BYTES), _Tail(STDERR_TAIL_BYTES)
        callback_errors: list[str] = []
        t0 = time.monotonic()
        try:
            proc = subprocess.Popen(
                full, cwd=local_cwd, env=client_env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=(os.name == "posix"),
            )
        except OSError as e:
            return ExecResult(127, False, time.monotonic() - t0, "", f"cannot start {full[0]}: {e}")

        def read_stdout() -> None:
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace")
                if on_stdout_line is not None:
                    try:
                        on_stdout_line(line.rstrip("\r\n"))
                    except Exception as e:  # never let a consumer bug hang the pipe
                        if len(callback_errors) < 5:
                            callback_errors.append(repr(e))
                else:
                    out_tail.add(line)

        def read_stderr() -> None:
            assert proc.stderr is not None
            for chunk in iter(lambda: proc.stderr.read1(65536), b""):
                err_tail.add(chunk.decode("utf-8", errors="replace"))

        readers = [threading.Thread(target=read_stdout, daemon=True),
                   threading.Thread(target=read_stderr, daemon=True)]
        for t in readers:
            t.start()

        host_killed = False
        deadline = None if not timeout_s else timeout_s + KILL_AFTER_S + self.host_grace_s
        try:
            proc.wait(timeout=deadline)
        except subprocess.TimeoutExpired:
            host_killed = True
            _kill_tree(proc)
            self._after_host_kill()
            proc.wait()
        except BaseException:           # KeyboardInterrupt: don't leave orphans behind
            _kill_tree(proc)
            self._after_host_kill()
            raise
        for t in readers:
            t.join(timeout=10)
        if any(t.is_alive() for t in readers):
            # A grandchild still holds the pipes open: kill the whole group.
            _kill_tree(proc)
            for t in readers:
                t.join(timeout=5)
        if not any(t.is_alive() for t in readers):
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except (OSError, AttributeError):
                    pass
        duration = time.monotonic() - t0
        rc = proc.returncode if proc.returncode is not None else -1
        timed_out = host_killed or bool(
            timeout_s and rc in (124, 137, -9, -15) and duration >= timeout_s - 0.5)
        stderr = err_tail.text()
        if err_tail.dropped:
            stderr = "...[stderr truncated]\n" + stderr
        if callback_errors:
            stderr += f"\n[agentic-bench] stdout consumer raised: {'; '.join(callback_errors)}\n"
        if host_killed:
            stderr += f"\n[agentic-bench] killed by the host after {duration:.0f}s (timeout {timeout_s:g}s)\n"
        return ExecResult(rc, timed_out, duration, out_tail.text(), stderr)


# ========================================================================== local
class LocalSandbox(Sandbox):
    mode = "local"
    host_grace_s = 10.0

    def _start(self) -> None:
        self.log(f"local sandbox at {self.workdir} (commands run on the host)")
        if self.tech_setup.strip():
            self.log("technology setup NOT run in local mode (install the toolchain yourself): "
                     + self.tech_setup.strip().replace("\n", "; ")[:500])

    def path(self, host_path: Path) -> str:
        return str(Path(host_path))

    def _local_cwd(self, cwd: str | None) -> str:
        if not cwd:
            return str(self.workdir)
        p = Path(cwd)
        return str(p if p.is_absolute() else self.workdir / p)

    def host_env(self, env: dict) -> dict:
        pass_env = set(get(self.cfg, "sandbox.pass_env", []) or [])
        out = {k: v for k, v in os.environ.items()
               if not k.startswith("CLAUDE") or k in LOCAL_CLAUDE_ENV_ALLOW or k in pass_env}
        out.update({k: str(v) for k, v in env.items()})
        return out

    def _command(self, argv, *, env, timeout_s, as_root, cwd):
        if as_root:
            self.log("note: as_root ignored in local mode")
        full = list(argv)
        if timeout_s:
            tb = _timeout_bin()
            if tb:
                full = _timeout_prefix(tb, timeout_s) + full
        return full, self.host_env(env)


# ========================================================================= docker
_live_containers: set[str] = set()
_live_lock = threading.Lock()


def _cleanup_containers() -> None:
    with _live_lock:
        names = list(_live_containers)
    for n in names:
        subprocess.run(["docker", "rm", "-f", n], capture_output=True)


atexit.register(_cleanup_containers)


class DockerSandbox(Sandbox):
    mode = "docker"
    host_grace_s = 30.0

    def __init__(self, cfg: dict, **kw):
        super().__init__(cfg, **kw)
        self.image = str(get(cfg, "sandbox.image", "agentic-bench:latest"))
        self.user = str(get(cfg, "sandbox.user", "agent"))
        self._uid_ok = True

    # ----------------------------------------------------------------- docker
    def _docker(self, *args: str, timeout: float | None = 300) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(["docker", *args], capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            return subprocess.CompletedProcess(e.cmd, 124, "", f"docker {args[0]} timed out")
        except OSError as e:
            return subprocess.CompletedProcess(["docker", *args], 127, "", f"docker not runnable: {e}")

    def _root(self, script: str, timeout: float = 600) -> subprocess.CompletedProcess:
        return self._docker("exec", "-u", "root", self.name, "bash", "-c", script, timeout=timeout)

    def _start(self) -> None:
        self._docker("rm", "-f", self.name, timeout=60)           # stale container of a crashed run
        cpus = get(self.cfg, "sandbox.cpus", 4)
        try:
            cpus = min(float(cpus), float(os.cpu_count() or 1))
        except (TypeError, ValueError):
            pass
        args = ["run", "-d", "--init", "-u", "root", "--name", self.name,
                "--label", "agentic-bench=1",
                "--cpus", f"{cpus:g}" if isinstance(cpus, float) else str(cpus),
                "--memory", str(get(self.cfg, "sandbox.memory", "8g")),
                "--network", str(get(self.cfg, "sandbox.network", "bridge")),
                "-v", f"{self.workdir}:{config.CONTAINER_WORKDIR}"]
        args += ["-w", config.CONTAINER_WORKDIR, self.image, "sleep", "infinity"]
        self.log(f"$ docker {_summarize_argv(args)}")
        r = self._docker(*args, timeout=300)
        if r.returncode != 0:
            raise RuntimeError(f"docker run failed for {self.name}: {(r.stderr or r.stdout).strip()}")
        with _live_lock:
            _live_containers.add(self.name)
        self.log(f"container {self.name} started from {self.image} ({r.stdout.strip()[:12]})")
        self._fix_uid()
        if self.tech_setup.strip():
            self.log("running technology setup as root")
            res = self.exec(["bash", "-lc", self.tech_setup], as_root=True, timeout_s=3600, log_stdout=True)
            if res.returncode != 0:
                raise RuntimeError(f"technology setup failed in {self.name} (exit {res.returncode}"
                                   f"{', timed out' if res.timed_out else ''}); see {self.log_path}")

    def _fix_uid(self) -> None:
        """Make the container user own files with the host user's uid/gid (bind mounts
        keep numeric ids, so a mismatch would make /work unwritable or host files foreign)."""
        if os.name != "posix" or self.user == "root" or not get(self.cfg, "sandbox.remap_uid", True):
            return
        uid, gid = os.getuid(), os.getgid()
        if uid == 0:
            return
        r = self._docker("exec", self.name, "id", "-u", self.user, timeout=60)
        cur = r.stdout.strip()
        if r.returncode != 0:
            self.log(f"warning: user {self.user!r} not found in {self.image}: {r.stderr.strip()}")
            self._uid_ok = False
            return
        if cur == str(uid):
            return
        self.log(f"remapping container user {self.user} uid {cur} -> {uid}, gid -> {gid}")
        u = shlex.quote(self.user)
        r = self._root(f"set -e; groupmod -o -g {gid} \"$(id -gn {u})\"; usermod -o -u {uid} {u}; "
                       f"chown -R {uid}:{gid} \"$(getent passwd {u} | cut -d: -f6)\"")
        if r.returncode != 0:
            self._uid_ok = False
            self.log(f"warning: uid remap failed ({r.stderr.strip()[:500]}); making /work world-writable")
            self._root(f"chmod -R a+rwX {config.CONTAINER_WORKDIR}")

    def _close(self) -> None:
        if os.name == "posix" and os.getuid() != 0:
            # Files written as root (setup, as_root commands) would otherwise be
            # undeletable for the host user.
            self._root(f"chown -R {os.getuid()}:{os.getgid()} {config.CONTAINER_WORKDIR}", timeout=600)
        r = self._docker("rm", "-f", self.name, timeout=120)
        with _live_lock:
            _live_containers.discard(self.name)
        self.log(f"container {self.name} removed (exit {r.returncode})")

    def _after_host_kill(self) -> None:
        self.log("host-side kill of the docker client; the in-container `timeout` reaps the command")

    # ------------------------------------------------------------------ paths
    def path(self, host_path: Path) -> str:
        p = Path(host_path).expanduser().resolve()
        try:
            rel = p.relative_to(self.workdir)
        except ValueError:
            raise ValueError(f"{p} is not inside the sandbox work dir {self.workdir}") from None
        s = rel.as_posix()
        return config.CONTAINER_WORKDIR if s == "." else f"{config.CONTAINER_WORKDIR}/{s}"


    def _command(self, argv, *, env, timeout_s, as_root, cwd):
        if not cwd:
            wd = config.CONTAINER_WORKDIR
        elif cwd.startswith("/"):
            wd = cwd
        else:
            wd = f"{config.CONTAINER_WORKDIR}/{cwd}"
        full = ["docker", "exec", "-i", "-u", "root" if as_root else self.user, "-w", wd]
        client_env = dict(os.environ)
        for key in get(self.cfg, "sandbox.pass_env", []) or []:
            if key in os.environ and key not in env:
                full += ["-e", key]                  # value taken from the client env: never in argv/logs
        for key, value in env.items():
            full += ["-e", f"{key}={value}"]
        full.append(self.name)
        if timeout_s:
            full += _timeout_prefix("timeout", timeout_s)
        full += argv
        return full, client_env


# ======================================================================== factory
def open_sandbox(cfg: dict, *, name: str, workdir: Path, log_path: Path, tech_setup: str = "") -> Sandbox:
    """Create the sandbox for one job. Use `with open_sandbox(...) as sb:` (start/close)."""
    mode = resolve_mode(cfg)
    kw = dict(name=name, workdir=Path(workdir), log_path=Path(log_path), tech_setup=tech_setup)
    if mode == "docker":
        return DockerSandbox(cfg, **kw)
    if mode == "local":
        return LocalSandbox(cfg, **kw)
    raise ValueError(f"unknown sandbox.mode {mode!r} (expected 'docker' or 'local')")


def in_container() -> bool:
    return Path("/.dockerenv").exists() or os.environ.get("AGENTIC_BENCH_IN_IMAGE") == "1"


def docker_usable(cfg: dict) -> bool:
    if not shutil.which("docker"):
        return False
    image = str(get(cfg, "sandbox.image", "agentic-bench:latest"))
    try:
        r = subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def resolve_mode(cfg: dict) -> str:
    """docker | local. `auto` picks docker when the sandbox image is usable here."""
    mode = str(get(cfg, "sandbox.mode", "auto"))
    if mode == "auto":
        return "docker" if docker_usable(cfg) else "local"
    if mode not in ("docker", "local"):
        raise ValueError(f"unknown sandbox.mode {mode!r} (expected auto, docker or local)")
    return mode


def environment_notes(workspace: Path | None = None) -> str:
    """Environment description rendered into agent briefs as {{SANDBOX_NOTES}}."""
    where = f"`{workspace}`" if workspace else "the directory your brief names"
    if in_container():
        return (
            "You run inside the disposable `agentic-bench` Docker container (Ubuntu 24.04) as the "
            "non-root user `agent` with passwordless `sudo`, so you may install system packages "
            f"(`sudo apt-get install -y ...`). Network access is available. Your workspace is {where}; "
            "only it is kept and evaluated. Several builders run in parallel in this container: never "
            "touch other directories of the repository, and don't change global state other builders "
            "rely on (no removing packages, no global config edits)."
        )
    return (
        "You run directly on a developer's machine, in parallel with other agents. Your workspace is "
        f"{where}: keep all work there. Allowed outside it: temporary directories you create "
        "(`mktemp -d`) and the standard per-user caches of package managers (pip/uv, npm, cargo, go, "
        "maven/gradle, nuget). Do not read or modify other files on the machine or in the repository, "
        "do not install system-wide packages, do not use sudo and do not change global configuration. "
        "If a toolchain you need is missing, record it as a limitation instead of working around it "
        "outside your workspace."
    )


# ========================================================================= doctor
def _run_check(argv: list[str], timeout: float = 120) -> tuple[bool, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout:g}s"
    except OSError as e:
        return False, str(e)
    out = (r.stdout.strip() or r.stderr.strip()).splitlines()
    first = out[0][:120] if out else ""
    if r.returncode != 0:
        err = (r.stderr.strip() or r.stdout.strip()).splitlines()
        return False, f"exit {r.returncode}: {(err[-1] if err else '')[:160]}"
    return True, first


def doctor(cfg: dict) -> list[tuple[str, bool, str]]:
    """Environment checks for `python3 -m agentic_bench doctor`. Never prints secret values."""
    from .technologies import list_profiles

    checks: list[tuple[str, bool, str]] = []
    ok, detail = _run_check(["git", "--version"], 30)
    checks.append(("git", ok, detail))
    checks.append(("python", sys.version_info >= (3, 11), sys.version.split()[0]))
    checks.append(("running inside the agentic-bench image", True, "yes" if in_container() else
                   "no (builders use this machine's toolchains; `make shell` runs Claude Code in the image)"))
    mode = resolve_mode(cfg)
    checks.append(("harness sandbox", True, f"{mode} (sandbox.mode={get(cfg, 'sandbox.mode', 'auto')})"))
    profiles = list_profiles()
    if mode == "docker":
        image = str(get(cfg, "sandbox.image", "agentic-bench:latest"))
        checks.append((f"image {image}", True, "present"))
    for t in profiles:
        if not t.check:
            continue
        if mode == "docker" and not in_container():
            image = str(get(cfg, "sandbox.image", "agentic-bench:latest"))
            script = t.check
            if t.setup:
                script = (f"{{ {t.setup}\n}} >/tmp/abench-setup.log 2>&1 || "
                          f"{{ tail -n 3 /tmp/abench-setup.log >&2; exit 1; }}\n{t.check}")
            user = ["-u", "root"] if t.setup else []
            ok, detail = _run_check(["docker", "run", "--rm", *user, image, "bash", "-lc", script],
                                    900 if t.setup else 180)
            where = "image"
        else:
            ok, detail = _run_check(["bash", "-lc", t.check], 120)
            where = "here"
        checks.append((f"toolchain {t.id} ({where})", ok, detail))
    return checks


# ===================================================================== utilities
def remove_tree(cfg: dict, path: str | Path) -> None:
    """Delete a host directory robustly: read-only files are made writable first;
    files owned by another uid (written by a container) are removed through a
    throwaway container of the sandbox image."""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return

    def on_error(func, p, *_):
        try:
            os.chmod(p, 0o700)
            parent = os.path.dirname(p)
            if parent:
                os.chmod(parent, 0o700)
            func(p)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=on_error)
    else:  # pragma: no cover
        shutil.rmtree(path, onerror=on_error)
    if path.exists() and shutil.which("docker"):
        image = str(get(cfg, "sandbox.image", "agentic-bench:latest"))
        parent = path.resolve().parent
        subprocess.run(["docker", "run", "--rm", "-u", "root", "-v", f"{parent}:/x", image,
                        "rm", "-rf", f"/x/{path.name}"], capture_output=True, timeout=600)
    if path.exists():
        raise OSError(f"cannot remove {path}")
