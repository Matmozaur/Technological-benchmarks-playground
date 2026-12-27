"""The system under test: a delivered workspace that obeys the delivery contract.

``Subject(dir).run(args)`` runs ``bash <dir>/scripts/run.sh args...`` (CLI kind);
``Subject(dir).server()`` starts it as an HTTP server on a free port (HTTP kind).
Nothing here assumes a technology: the subject is only ever reached through its
``run`` script, stdin/stdout/stderr, exit codes and (for http) TCP.
"""
from __future__ import annotations

import contextlib
import http.client
import json as _json
import os
import random
import shlex
import signal
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from . import measure

__all__ = [
    "Subject", "RunResult", "Server", "HttpResult", "ServerStartError",
    "free_port", "kill_all_live",
]

DEFAULT_RUN = "scripts/run.sh"
READY_POLL_S = 0.005    # how often a starting server is checked: the resolution of startup_s
DEFAULT_MAX_OUTPUT = 128 * 1024 * 1024  # bytes kept per stream; the rest is drained and dropped

# Directory that contains the harness_lib package (= the harness dir when the
# orchestrator copied harness_lib into it). Stripped from the subject's PYTHONPATH
# so the harness never leaks its own modules (tests/, perf/) into a Python subject.
_LIB_PARENT = str(Path(__file__).resolve().parent.parent)

# Live process groups / servers, so a watchdog can kill what a timed-out test left behind.
_live_lock = threading.Lock()
_live_groups: set[int] = set()
_live_servers: set["Server"] = set()


def kill_all_live() -> int:
    """SIGKILL every subject process group / server still running. Returns how many."""
    with _live_lock:
        groups = list(_live_groups)
        servers = list(_live_servers)
    n = 0
    for srv in servers:
        try:
            srv.stop(grace_s=0.5)
            n += 1
        except Exception:
            pass
    for pgid in groups:
        if measure.kill_group(pgid, signal.SIGKILL):
            n += 1
    return n


class ServerStartError(AssertionError):
    """The subject's server exited or never became healthy.

    Subclasses AssertionError on purpose: a server that does not start is a
    *subject* failure, so the test is reported as ``failed``, not ``errored``.
    """


# --------------------------------------------------------------------- results
@dataclass
class RunResult:
    returncode: int
    stdout: str
    stderr: str
    stdout_bytes: bytes
    stderr_bytes: bytes
    duration_s: float
    timed_out: bool
    peak_rss_kb: int
    args: list[str] = field(default_factory=list)
    output_truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def crashed(self) -> bool:
        """Killed by a signal (directly, or 128+N as reported by the bash wrapper) or timed out."""
        return self.timed_out or self.returncode < 0 or self.returncode >= 128

    def describe(self, limit: int = 600) -> str:
        """Short human-readable summary for assertion messages."""
        def clip(s: str) -> str:
            s = s if len(s) <= limit else s[:limit] + f"...[{len(s) - limit} more chars]"
            return repr(s)
        return (f"args={self.args!r} exit={self.returncode} timed_out={self.timed_out} "
                f"duration={self.duration_s:.3f}s\n  stdout={clip(self.stdout)}\n  stderr={clip(self.stderr)}")


@dataclass
class HttpResult:
    status: int                      # 0 = no HTTP response (connection error / timeout)
    headers: dict[str, str]          # lower-case keys
    body: bytes
    duration_s: float
    error: str = ""                  # set when status == 0

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """Parsed JSON body; AssertionError (→ test *failed*) when the body is not JSON."""
        if self.status == 0:
            raise AssertionError(f"no HTTP response: {self.error}")
        try:
            return _json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise AssertionError(f"response body is not valid JSON ({e}); status={self.status} "
                                 f"body={self.body[:300]!r}") from None

    def describe(self, limit: int = 400) -> str:
        if self.status == 0:
            return f"no response ({self.error})"
        return f"status={self.status} body={self.body[:limit]!r}"


# --------------------------------------------------------------------- helpers
def free_port(host: str = "127.0.0.1") -> int:
    """A random free port below the ephemeral range, so that neither outgoing connections
    nor a harness running in parallel are likely to take it before the subject binds it."""
    for _ in range(50):
        port = random.randrange(15000, 32000)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def _nodelay(conn: http.client.HTTPConnection) -> None:
    """Disable Nagle on the client side so the harness never adds 40 ms delayed-ACK stalls."""
    try:
        conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except (OSError, AttributeError):
        pass


def _subject_env(extra: Mapping[str, Any] | None) -> dict[str, str]:
    env = dict(os.environ)
    pp = env.get("PYTHONPATH")
    if pp:
        parts = [p for p in pp.split(os.pathsep) if p and os.path.abspath(p) != _LIB_PARENT]
        if parts:
            env["PYTHONPATH"] = os.pathsep.join(parts)
        else:
            env.pop("PYTHONPATH", None)
    for k, v in (extra or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[str(k)] = str(v)
    return env


def _norm_args(args: Sequence[Any] | str | None) -> list[str]:
    if args is None:
        return []
    if isinstance(args, str):
        return shlex.split(args)
    return [os.fspath(a) if isinstance(a, os.PathLike) else str(a) for a in args]


def _reader(fd_file, sink: list, limit: int, state: dict) -> None:
    """Drain a pipe; keep the first ``limit`` bytes."""
    kept = 0
    fd = fd_file.fileno()
    try:
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            if kept < limit:
                take = chunk[: limit - kept]
                sink.append(take)
                kept += len(take)
                if len(take) < len(chunk):
                    state["truncated"] = True
            else:
                state["truncated"] = True
    except OSError:
        pass


def _writer(pipe, data: bytes) -> None:
    try:
        view = memoryview(data)
        for i in range(0, len(view), 1 << 16):
            pipe.write(view[i:i + (1 << 16)])
    except (BrokenPipeError, OSError, ValueError):
        pass  # the subject does not have to read its stdin
    finally:
        try:
            pipe.close()
        except OSError:
            pass


# --------------------------------------------------------------------- subject
class Subject:
    """A delivered workspace (already built). See ARCHITECTURE.md §6.1."""

    def __init__(self, subject_dir: str | os.PathLike, kind: str | None = None):
        self.dir = Path(subject_dir).resolve()
        self.delivery: dict = {}
        self.delivery_error: str | None = None
        path = self.dir / "delivery.json"
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.delivery = data
            else:
                self.delivery_error = "delivery.json is not a JSON object"
        except FileNotFoundError:
            self.delivery_error = "delivery.json not found"
        except (OSError, ValueError) as e:
            self.delivery_error = f"delivery.json unreadable: {e}"
        dkind = self.delivery.get("kind")
        self.kind: str = dkind if dkind in ("cli", "http") else (kind or "cli")
        run = self.delivery.get("run")
        run = run if isinstance(run, str) and run.strip() else DEFAULT_RUN
        if not (self.dir / run).is_file() and (self.dir / DEFAULT_RUN).is_file():
            run = DEFAULT_RUN
        self.run_script = run
        http_cfg = self.delivery.get("http")
        http_cfg = http_cfg if isinstance(http_cfg, dict) else {}
        self.port_env: str = str(http_cfg.get("port_env") or "PORT")
        if "healthcheck_path" in http_cfg:
            hp = http_cfg.get("healthcheck_path")
            self.healthcheck_path: str | None = str(hp) if hp else None
        else:
            self.healthcheck_path = "/health"
        if self.healthcheck_path and not self.healthcheck_path.startswith("/"):
            self.healthcheck_path = "/" + self.healthcheck_path

    def __repr__(self) -> str:
        return f"Subject({str(self.dir)!r}, kind={self.kind!r})"

    @property
    def run_path(self) -> Path:
        return self.dir / self.run_script

    # ------------------------------------------------------------------ cli
    def run(self, args: Sequence[Any] | str | None = None, stdin: Any = None, timeout: float = 30,
            env: Mapping[str, Any] | None = None, cwd: str | os.PathLike | None = None,
            max_output: int = DEFAULT_MAX_OUTPUT) -> RunResult:
        """Run ``bash <run script> *args`` and wait for it.

        ``stdin``: None (empty stdin, /dev/null), ``bytes``, ``str`` (utf-8 encoded),
        an ``os.PathLike`` (that file is opened and connected as stdin, best for big
        inputs), or a binary file object with ``fileno()``. ``env`` is merged over
        the harness environment (a ``None`` value removes a variable). ``cwd``
        defaults to the subject dir. On timeout the whole process group is killed
        (``timed_out=True``, ``returncode`` = -9). Never raises for subject behaviour.
        """
        argv = _norm_args(args)
        cmd = ["bash", str(self.run_path), *argv]
        stdin_arg: Any = subprocess.DEVNULL
        stdin_data: bytes | None = None
        to_close = None
        if stdin is None:
            pass
        elif isinstance(stdin, (bytes, bytearray, memoryview)):
            stdin_arg, stdin_data = subprocess.PIPE, bytes(stdin)
        elif isinstance(stdin, str):
            stdin_arg, stdin_data = subprocess.PIPE, stdin.encode("utf-8")
        elif isinstance(stdin, os.PathLike):
            to_close = open(os.fspath(stdin), "rb")
            stdin_arg = to_close
        elif hasattr(stdin, "fileno"):
            stdin_arg = stdin
        elif hasattr(stdin, "read"):
            data = stdin.read()
            stdin_arg, stdin_data = subprocess.PIPE, data.encode("utf-8") if isinstance(data, str) else bytes(data)
        else:
            raise TypeError(f"unsupported stdin type: {type(stdin).__name__}")

        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        state = {"truncated": False}
        timed_out = False
        t0 = time.perf_counter()
        try:
            proc = subprocess.Popen(
                cmd, cwd=os.fspath(cwd) if cwd is not None else str(self.dir), env=_subject_env(env),
                stdin=stdin_arg, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
            )
        except OSError as e:
            msg = f"failed to start subject: {e}"
            return RunResult(127, "", msg, b"", msg.encode(), 0.0, False, 0, argv)
        finally:
            if to_close:
                to_close.close()
        with _live_lock:
            _live_groups.add(proc.pid)
        sampler = measure.TreeSampler(proc.pid).start()
        readers = [
            threading.Thread(target=_reader, args=(proc.stdout, out_chunks, max_output, state), daemon=True),
            threading.Thread(target=_reader, args=(proc.stderr, err_chunks, max_output, state), daemon=True),
        ]
        for t in readers:
            t.start()
        writer = None
        if stdin_data is not None:
            writer = threading.Thread(target=_writer, args=(proc.stdin, stdin_data), daemon=True)
            writer.start()
        # Popen.wait(timeout) polls with sleeps of up to 50 ms; a blocking waitpid in a
        # helper thread + Event gives exact durations and no added latency.
        done = threading.Event()
        ended = {"t": None}

        def _wait() -> None:
            try:
                try:  # wait WITHOUT reaping: the zombie leader keeps the group id reserved ...
                    os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
                except (AttributeError, ChildProcessError, OSError):
                    pass
                ended["t"] = time.perf_counter()
                # ... so stragglers left in the group (background children) can be killed safely
                measure.kill_group(proc.pid, signal.SIGKILL)
                try:
                    # Reap with wait4: its rusage is the child's own peak RSS (max of the
                    # program and the descendants it waited for), exact even for runs too
                    # short for the /proc sampler to catch.
                    _, status, usage = os.wait4(proc.pid, 0)
                    proc.returncode = os.waitstatus_to_exitcode(status)
                    ended["maxrss_kb"] = int(usage.ru_maxrss)
                except (ChildProcessError, OSError, AttributeError, ValueError):
                    proc.wait()
            finally:
                if ended["t"] is None:
                    ended["t"] = time.perf_counter()
                done.set()

        threading.Thread(target=_wait, name=f"wait-{proc.pid}", daemon=True).start()
        try:
            if not done.wait(timeout):
                timed_out = True
                measure.kill_group(proc.pid, signal.SIGKILL)
                done.wait()
        except BaseException:
            measure.kill_group(proc.pid, signal.SIGKILL)
            done.wait(5)
            raise
        finally:
            duration = (ended["t"] or time.perf_counter()) - t0
            peak = max(sampler.stop(), int(ended.get("maxrss_kb") or 0))
            with _live_lock:
                _live_groups.discard(proc.pid)
        for t in readers:
            t.join(timeout=5)
        if writer is not None:
            writer.join(timeout=1)
        for p in (proc.stdout, proc.stderr):
            try:
                p.close()
            except OSError:
                pass
        out_b = b"".join(out_chunks)
        err_b = b"".join(err_chunks)
        return RunResult(
            returncode=proc.returncode if proc.returncode is not None else -9,
            stdout=out_b.decode("utf-8", errors="replace"),
            stderr=err_b.decode("utf-8", errors="replace"),
            stdout_bytes=out_b, stderr_bytes=err_b,
            duration_s=round(duration, 6), timed_out=timed_out, peak_rss_kb=peak,
            args=argv, output_truncated=state["truncated"],
        )

    # ----------------------------------------------------------------- http
    @contextlib.contextmanager
    def server(self, timeout: float = 60, env: Mapping[str, Any] | None = None, port: int | None = None,
               args: Sequence[Any] | None = None, stop_grace_s: float = 5.0) -> Iterator["Server"]:
        """Start the subject as a server and yield a :class:`Server` once it is healthy.

        Sets ``env[<http.port_env>] = port`` (default ``PORT``), waits until
        ``GET <healthcheck_path>`` (default ``/health``) answers < 500 — or until TCP
        accepts when delivery.json sets ``healthcheck_path`` to null — and raises
        :class:`ServerStartError` (with the server's stderr tail) when the process
        exits or ``timeout`` elapses. On exit: SIGTERM the group, wait
        ``stop_grace_s``, SIGKILL.
        """
        srv = Server._start(self, timeout=timeout, env=env, port=port, args=args)
        try:
            yield srv
        finally:
            srv.stop(grace_s=stop_grace_s)


class Server:
    """A running subject server. Created by :meth:`Subject.server`."""

    def __init__(self, subject: Subject, proc: subprocess.Popen, port: int, out_f, err_f):
        self.subject = subject
        self.proc = proc
        self.pid = proc.pid
        self.port = port
        self.host = "127.0.0.1"
        self._out_f = out_f
        self._err_f = err_f
        self._sampler = measure.TreeSampler(proc.pid).start()
        self.stopped = False
        self._log_cache: tuple[str, str] | None = None   # (stdout, stderr) tails kept after stop()
        self.shutdown: dict | None = None
        self.startup_s: float | None = None

    @property
    def base_url(self) -> str:
        h = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{h}:{self.port}"

    # ------------------------------------------------------------ lifecycle
    @classmethod
    def _start(cls, subject: Subject, timeout: float, env, port, args) -> "Server":
        port = int(port) if port else free_port()
        full_env = dict(env or {})
        full_env[subject.port_env] = str(port)
        out_f = tempfile.TemporaryFile(prefix="subject-stdout-")
        err_f = tempfile.TemporaryFile(prefix="subject-stderr-")
        t0 = time.monotonic()
        try:
            proc = subprocess.Popen(
                ["bash", str(subject.run_path), *_norm_args(args)], cwd=str(subject.dir),
                env=_subject_env(full_env), stdin=subprocess.DEVNULL, stdout=out_f, stderr=err_f,
                start_new_session=True,
            )
        except OSError as e:
            out_f.close()
            err_f.close()
            raise ServerStartError(f"could not start server: {e}") from None
        srv = cls(subject, proc, port, out_f, err_f)
        with _live_lock:
            _live_servers.add(srv)
        try:
            srv._wait_ready(timeout)
        except BaseException:
            srv.stop(grace_s=1.0)
            raise
        srv.startup_s = round(time.monotonic() - t0, 3)
        return srv

    def _wait_ready(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        last = "no attempt yet"
        hc = self.subject.healthcheck_path
        while True:
            rc = self.proc.poll()
            if rc is not None:
                raise ServerStartError(
                    f"server exited with code {rc} before becoming ready (port {self.port}, "
                    f"{self.subject.port_env}={self.port})\n{self._tail()}")
            if hc:
                r = self._raw_request("127.0.0.1", "GET", hc, None, {}, 2.0)
                if r.status == 0:  # nothing on IPv4: maybe the server bound to ::1 only
                    r6 = self._raw_request("::1", "GET", hc, None, {}, 2.0)
                    if r6.status:
                        r = r6
                        self.host = "::1"
                if r.status and r.status < 500:
                    return
                last = f"GET {hc}: " + (f"HTTP {r.status} {r.body[:200]!r}" if r.status else r.error)
            else:
                for host in ("127.0.0.1", "::1"):
                    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
                    try:
                        with socket.socket(fam, socket.SOCK_STREAM) as s:
                            s.settimeout(1.0)
                            s.connect((host, self.port))
                        self.host = host
                        return
                    except OSError as e:
                        if host == "127.0.0.1":
                            last = f"TCP connect 127.0.0.1:{self.port}: {e}"
            if time.monotonic() >= deadline:
                raise ServerStartError(
                    f"server not ready after {timeout:g}s (last check: {last})\n{self._tail()}")
            time.sleep(READY_POLL_S)

    def alive(self) -> bool:
        return self.proc.poll() is None

    @property
    def returncode(self) -> int | None:
        return self.proc.poll()

    def stop(self, grace_s: float = 5.0) -> dict:
        """SIGTERM the group, wait ``grace_s``, SIGKILL. Idempotent.

        Returns ``{"returncode", "graceful", "duration_s"}`` (also kept in ``.shutdown``).
        """
        if self.stopped:
            return self.shutdown or {}
        self.stopped = True
        self._sampler.stop()
        self.shutdown = measure.terminate_group(self.proc, grace_s=grace_s)
        with _live_lock:
            _live_servers.discard(self)
        self._log_cache = (self._read_tail(self._out_f, 1 << 20), self._read_tail(self._err_f, 1 << 20))
        for f in (self._out_f, self._err_f):
            try:
                f.close()
            except OSError:
                pass
        return self.shutdown

    def __del__(self):  # best effort, never leave a server behind
        try:
            if not self.stopped and self.proc.poll() is None:
                measure.kill_group(self.proc.pid, signal.SIGKILL)
        except Exception:
            pass

    # ------------------------------------------------------------- metrics
    def peak_rss_kb(self) -> int:
        return self._sampler.peak_kb()

    def rss_kb(self) -> int:
        """Current RSS of the server's process tree (kB)."""
        try:
            return self._sampler.sample_once()
        except Exception:
            return self._sampler.current_kb()

    # ---------------------------------------------------------------- logs
    @staticmethod
    def _read_tail(f, tail: int) -> str:
        try:
            fd = f.fileno()
            size = os.fstat(fd).st_size
            start = max(0, size - tail)
            return os.pread(fd, size - start, start).decode("utf-8", errors="replace")
        except (OSError, ValueError):
            return ""

    def stdout_text(self, tail: int = 20000) -> str:
        if self._log_cache is not None:
            return self._log_cache[0][-tail:]
        return self._read_tail(self._out_f, tail)

    def stderr_text(self, tail: int = 20000) -> str:
        if self._log_cache is not None:
            return self._log_cache[1][-tail:]
        return self._read_tail(self._err_f, tail)

    def logs(self, tail: int = 20000) -> str:
        """Tail of the server's stdout and stderr, labelled."""
        return f"--- server stdout (tail) ---\n{self.stdout_text(tail)}\n--- server stderr (tail) ---\n{self.stderr_text(tail)}"

    def _tail(self) -> str:
        return f"--- server stderr (tail) ---\n{self.stderr_text(4000)}\n--- server stdout (tail) ---\n{self.stdout_text(1500)}"

    # ------------------------------------------------------------- requests
    def _raw_request(self, host: str, method: str, path: str, body: bytes | None,
                     headers: dict, timeout: float) -> HttpResult:
        if not path.startswith("/"):
            path = "/" + path
        t0 = time.perf_counter()
        conn = http.client.HTTPConnection(host, self.port, timeout=timeout)
        try:
            conn.connect()
            _nodelay(conn)
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            hdrs: dict[str, str] = {}
            for k, v in resp.getheaders():
                k = k.lower()
                hdrs[k] = f"{hdrs[k]}, {v}" if k in hdrs else v
            return HttpResult(resp.status, hdrs, data, round(time.perf_counter() - t0, 6))
        except (OSError, http.client.HTTPException, ValueError) as e:
            return HttpResult(0, {}, b"", round(time.perf_counter() - t0, 6),
                              error=f"{type(e).__name__}: {e}")
        finally:
            conn.close()

    def request(self, method: str, path: str, json: Any = None, body: bytes | str | None = None,
                headers: Mapping[str, str] | None = None, timeout: float = 10) -> HttpResult:
        """Send one request. Never raises for HTTP errors (4xx/5xx are normal results);
        connection errors / timeouts give ``status == 0`` and ``error``."""
        hdrs = dict(headers or {})
        data: bytes | None
        if json is not None:
            data = _json.dumps(json).encode("utf-8")
            if not any(k.lower() == "content-type" for k in hdrs):
                hdrs["Content-Type"] = "application/json"
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
        return self._raw_request(self.host, method.upper(), path, data, hdrs, timeout)

    def get(self, path: str, **kw) -> HttpResult:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw) -> HttpResult:
        return self.request("POST", path, **kw)

    def put(self, path: str, **kw) -> HttpResult:
        return self.request("PUT", path, **kw)

    def patch(self, path: str, **kw) -> HttpResult:
        return self.request("PATCH", path, **kw)

    def delete(self, path: str, **kw) -> HttpResult:
        return self.request("DELETE", path, **kw)

    def __repr__(self) -> str:
        return f"Server({self.base_url}, pid={self.pid}, alive={self.alive()})"
