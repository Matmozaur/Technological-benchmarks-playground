#!/usr/bin/env python3
"""Run ONE command once, black-box, and report exactly what happened as JSON.

Stdlib only (Python >= 3.9, Linux). Typical use from the QA cwd:

    python3 run_case.py --name empty_stdin --stdin-text '' --expect-exit 0 \
        --save-dir evidence/adversarial-tester/cases -- bash subject/scripts/run.sh

    python3 run_case.py --name invalid_utf8 --stdin-text 'caf\\xc3\\x28 \\xff\\xfe' --escapes \
        -- bash subject/scripts/run.sh --format json

    python3 run_case.py --name sigpipe --stdin big.txt --head-lines 1 -- bash subject/scripts/run.sh
    python3 run_case.py --name sigterm --stdin /dev/zero --signal TERM --signal-after 1 -- bash subject/scripts/run.sh
    python3 run_case.py --name devfull --stdin small.txt --stdout-full -- bash subject/scripts/run.sh

What is measured / detected
  exit_code        process exit status (negative = killed by that signal number)
  signal           signal name when killed directly, or when a shell reported 128+N
  timed_out        the command exceeded --timeout (the whole process group is killed)
  duration_s       wall clock from spawn to exit
  peak_rss_kb      max RSS of the largest process in the tree (wait4 rusage, exact)
  peak_tree_rss_kb peak of the SUM of RSS over all processes of the session (sampled ~50 ms)
  stack_trace      an unhandled-exception / panic / sanitizer signature found in stderr
  leftover_pids    processes of the session still alive after the leader exited (killed)
  verdict          ok | crash | stack_trace | hang | killed | unexpected_exit
                   crash = fatal signal (SEGV/ABRT/BUS/FPE/ILL/SYS) directly or via a shell
                   killed = SIGKILL we did not send (often the OOM killer)

The JSON goes to stdout (or --out FILE). Full stdout/stderr are kept in
--save-dir as <name>.stdout / <name>.stderr; the JSON holds the first
--max-capture bytes of each. Exit status of this script: 0 = verdict ok,
3 = any other verdict, 2 = usage error.
"""
from __future__ import annotations

import argparse
import codecs
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time

FATAL_SIGNALS = {signal.SIGSEGV, signal.SIGABRT, signal.SIGBUS, signal.SIGFPE, signal.SIGILL, signal.SIGSYS}

# (kind, regex, strong). Strong signatures => verdict "stack_trace"; weak ones only set stack_trace_weak.
STACK_PATTERNS = [
    ("python", re.compile(r"Traceback \(most recent call last\)"), True),
    ("java/jvm", re.compile(r"Exception in thread \"|^\s+at [\w$.<>/]+\([\w$]+\.(?:java|kt|scala|groovy|clj):\d+\)", re.M), True),
    ("go", re.compile(r"^panic: |^goroutine \d+ \[running\]|^fatal error: ", re.M), True),
    ("rust", re.compile(r"thread '[^']*' panicked at|^note: run with `RUST_BACKTRACE=1`", re.M), True),
    ("node", re.compile(r"^\s+at (?:.+ \()?(?:file://)?/?[^\s()]+:\d+:\d+\)?$|^node:internal/|^Uncaught ", re.M), True),
    ("dotnet", re.compile(r"^Unhandled exception\.|^\s+at .+ in .+:line \d+$", re.M), True),
    ("native", re.compile(r"Segmentation fault|core dumped|AddressSanitizer|UndefinedBehaviorSanitizer|"
                          r"stack smashing detected|double free|free\(\): invalid|terminate called after throwing", re.I), True),
    ("ruby", re.compile(r"^\S+\.rb:\d+:in [`'].*\(\w+(?:::\w+)*Error\)", re.M), True),
    ("php", re.compile(r"PHP (?:Fatal|Parse) error|^Stack trace:\s*\n#0 ", re.M), True),
    ("erlang/elixir", re.compile(r"\*\* \(\w+(?:\.\w+)*(?:Error|Exception)\)|=CRASH REPORT|\{\"init terminating", re.M), True),
    ("haskell", re.compile(r"^\S+: Prelude\.|CallStack \(from HasCallStack\)", re.M), True),
    ("generic", re.compile(r"\bstack ?trace\b|\bunhandled\b|\bpanic(?:ked)?\b|\bfatal\b", re.I), False),
]

PAGE_KB = os.sysconf("SC_PAGE_SIZE") // 1024


def detect_stack_trace(stderr_text: str) -> tuple[str | None, bool, str | None]:
    """Return (kind, strong, first matching line)."""
    weak = None
    for kind, rx, strong in STACK_PATTERNS:
        m = rx.search(stderr_text)
        if not m:
            continue
        line_start = stderr_text.rfind("\n", 0, m.start()) + 1
        line_end = stderr_text.find("\n", m.end())
        line = stderr_text[line_start: line_end if line_end >= 0 else None].strip()[:300]
        if strong:
            return kind, True, line
        if weak is None:
            weak = (kind, False, line)
    return weak if weak else (None, False, None)


def session_pids(sid: int) -> list[int]:
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                data = f.read()
            fields = data[data.rfind(b")") + 2:].split()
            if int(fields[3]) == sid:  # field 6 = session
                out.append(int(name))
        except (OSError, IndexError, ValueError):
            continue
    return out


def tree_rss_kb(sid: int) -> int:
    total = 0
    for pid in session_pids(sid):
        try:
            with open(f"/proc/{pid}/statm", "rb") as f:
                total += int(f.read().split()[1]) * PAGE_KB
        except (OSError, IndexError, ValueError):
            continue
    return total


def signame(num: int) -> str:
    try:
        return signal.Signals(num).name
    except ValueError:
        return f"SIG{num}"


def kill_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def decode_head(data: bytes, limit: int) -> str:
    return data[:limit].decode("utf-8", "backslashreplace")


def parse_exit_list(text: str | None) -> set[int] | None:
    if not text:
        return None
    out: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part[1:]:
            lo, hi = part.split("-", 1)
            out.update(range(int(lo), int(hi) + 1))
        elif part:
            out.add(int(part))
    return out


def run_case(cmd: list[str], *, stdin_file: str | None = None, stdin_bytes: bytes | None = None,
             stdin_closed: bool = False, stdout_mode: str = "capture", head_lines: int = 0,
             timeout: float = 30.0, kill_grace: float = 2.0, cwd: str | None = None,
             env: dict | None = None, send_signal: str | None = None, signal_after: float = 1.0,
             signal_target: str = "leader", expect_exit: set[int] | None = None,
             max_capture: int = 4096, save_dir: str | None = None, name: str = "case",
             sample_interval: float = 0.05) -> dict:
    """Run cmd once; return the result dict (see module docstring). Importable."""
    tmp = tempfile.mkdtemp(prefix="run_case-")
    out_path = os.path.join(tmp, "stdout")
    err_path = os.path.join(tmp, "stderr")
    err_f = open(err_path, "wb")
    out_f = None
    stdin_arg: object = subprocess.DEVNULL
    stdin_desc = "devnull"
    stdin_handle = None
    if stdin_file is not None:
        stdin_handle = open(stdin_file, "rb")
        stdin_arg, stdin_desc = stdin_handle, f"file:{stdin_file}"
    elif stdin_bytes is not None:
        p = os.path.join(tmp, "stdin")
        with open(p, "wb") as f:
            f.write(stdin_bytes)
        stdin_handle = open(p, "rb")
        stdin_arg, stdin_desc = stdin_handle, f"bytes:{len(stdin_bytes)}"
    elif stdin_closed:
        stdin_arg, stdin_desc = None, "closed"

    close_fds_in_child: list[int] = []
    if stdin_closed:
        close_fds_in_child.append(0)
    if stdout_mode == "closed":
        stdout_arg = None
        close_fds_in_child.append(1)
    elif stdout_mode == "full":
        stdout_arg = open("/dev/full", "wb")
    elif stdout_mode == "head":
        stdout_arg = subprocess.PIPE
    else:
        out_f = open(out_path, "wb")
        stdout_arg = out_f

    def _pre() -> None:  # runs in the child after dup2 + setsid
        for fd in close_fds_in_child:
            try:
                os.close(fd)
            except OSError:
                pass

    full_env = dict(os.environ)
    if env:
        full_env.update(env)

    t0 = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, stdin=stdin_arg, stdout=stdout_arg, stderr=err_f, cwd=cwd, env=full_env,
                                start_new_session=True, preexec_fn=_pre if close_fds_in_child else None)
    except OSError as e:
        err_f.close()
        return {"name": name, "cmd": cmd, "error": f"spawn failed: {e}", "verdict": "unexpected_exit",
                "exit_code": None, "signal": None, "timed_out": False, "duration_s": 0.0}

    waited: dict = {}

    def _waiter() -> None:
        _, status, ru = os.wait4(proc.pid, 0)
        waited["t"] = time.monotonic()
        waited["status"] = status
        waited["maxrss_kb"] = ru.ru_maxrss

    peak_tree = [0]
    stop_sampling = threading.Event()

    def _sampler() -> None:
        while not stop_sampling.is_set():
            peak_tree[0] = max(peak_tree[0], tree_rss_kb(proc.pid))
            stop_sampling.wait(sample_interval)

    head_buf: list[bytes] = []

    def _head_reader() -> None:
        try:
            for _ in range(head_lines):
                line = proc.stdout.readline()
                if not line:
                    break
                head_buf.append(line)
        finally:
            proc.stdout.close()  # the writer now gets EPIPE / SIGPIPE, like `| head -N`

    threads = [threading.Thread(target=_waiter, daemon=True), threading.Thread(target=_sampler, daemon=True)]
    if stdout_mode == "head":
        threads.append(threading.Thread(target=_head_reader, daemon=True))
    for t in threads:
        t.start()

    signal_sent_at = None
    if send_signal:
        sig = getattr(signal, "SIG" + send_signal.upper().removeprefix("SIG"))
        threads[0].join(signal_after)
        if threads[0].is_alive():
            signal_sent_at = time.monotonic()
            if signal_target == "group":
                kill_group(proc.pid, sig)
            else:
                try:
                    os.kill(proc.pid, sig)
                except ProcessLookupError:
                    pass

    remaining = max(0.0, timeout - (time.monotonic() - t0))
    threads[0].join(remaining)
    timed_out = threads[0].is_alive()
    if timed_out:
        kill_group(proc.pid, signal.SIGTERM)
        threads[0].join(kill_grace)
        if threads[0].is_alive():
            kill_group(proc.pid, signal.SIGKILL)
            threads[0].join(5)
    t_end = waited.get("t", time.monotonic())

    leftovers = [p for p in session_pids(proc.pid) if p != proc.pid]
    if leftovers:
        kill_group(proc.pid, signal.SIGKILL)
    stop_sampling.set()
    threads[1].join(1)
    if stdout_mode == "head":
        threads[2].join(1)
    for h in (stdin_handle, out_f, err_f, stdout_arg if stdout_mode == "full" else None):
        if h:
            try:
                h.close()
            except OSError:
                pass

    status = waited.get("status")
    exit_code = os.waitstatus_to_exitcode(status) if status is not None else None
    proc.returncode = exit_code if exit_code is not None else -9  # keep Popen from re-waiting

    stdout_bytes = b"".join(head_buf) if stdout_mode == "head" else (
        open(out_path, "rb").read() if stdout_mode == "capture" else b"")
    stderr_bytes = open(err_path, "rb").read()
    stderr_text = stderr_bytes.decode("utf-8", "backslashreplace")

    sig_name = None
    sig_num = None
    via_shell = False
    if exit_code is not None and exit_code < 0:
        sig_num = -exit_code
    elif exit_code is not None and 128 < exit_code <= 128 + 64:
        sig_num, via_shell = exit_code - 128, True
    if sig_num:
        sig_name = signame(sig_num)

    st_kind, st_strong, st_line = detect_stack_trace(stderr_text)
    we_sent = {signal.SIGTERM, signal.SIGKILL} if timed_out else set()
    if send_signal and signal_sent_at is not None:
        we_sent.add(getattr(signal, "SIG" + send_signal.upper().removeprefix("SIG")))
    if stdout_mode in ("head", "closed"):
        we_sent.add(signal.SIGPIPE)

    if timed_out:
        verdict = "hang"
    elif sig_num and sig_num in {int(s) for s in FATAL_SIGNALS}:
        verdict = "crash"
    elif sig_num == int(signal.SIGKILL) and int(signal.SIGKILL) not in {int(s) for s in we_sent}:
        verdict = "killed"
    elif st_strong:
        verdict = "stack_trace"
    elif sig_num and sig_num not in {int(s) for s in we_sent} and not via_shell:
        verdict = "unexpected_exit"
    elif expect_exit is not None and exit_code not in expect_exit:
        verdict = "unexpected_exit"
    else:
        verdict = "ok"

    saved = {}
    if save_dir:
        os.makedirs(save_dir, exist_ok=True)
        for label, data in (("stdout", stdout_bytes), ("stderr", stderr_bytes)):
            p = os.path.join(save_dir, f"{name}.{label}")
            with open(p, "wb") as f:
                f.write(data)
            saved[label] = p

    result = {
        "name": name,
        "cmd": cmd,
        "cmd_shell": " ".join(shlex.quote(c) for c in cmd),
        "cwd": cwd or os.getcwd(),
        "stdin": stdin_desc,
        "stdout_mode": stdout_mode + (f":{head_lines}" if stdout_mode == "head" else ""),
        "timeout_s": timeout,
        "exit_code": exit_code,
        "signal": sig_name,
        "signal_via_shell": via_shell,
        "timed_out": timed_out,
        "duration_s": round(t_end - t0, 4),
        "signal_sent": send_signal.upper() if signal_sent_at else None,
        "exit_after_signal_s": round(t_end - signal_sent_at, 4) if signal_sent_at and not timed_out else None,
        "peak_rss_kb": waited.get("maxrss_kb"),
        "peak_tree_rss_kb": peak_tree[0] or None,
        "stdout_bytes": len(stdout_bytes),
        "stderr_bytes": len(stderr_bytes),
        "stdout_lines": stdout_bytes.count(b"\n"),
        "stderr_lines": len(stderr_text.strip().splitlines()) if stderr_text.strip() else 0,
        "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
        "stdout_head": decode_head(stdout_bytes, max_capture),
        "stderr_head": decode_head(stderr_bytes, max_capture),
        "stack_trace": st_kind if st_strong else None,
        "stack_trace_weak": st_kind if (st_kind and not st_strong) else None,
        "stack_trace_line": st_line,
        "stderr_last_line": (stderr_text.strip().splitlines() or [""])[-1][:300],
        "leftover_pids": leftovers,
        "expect_exit": sorted(expect_exit) if expect_exit is not None else None,
        "verdict": verdict,
        "saved": saved,
    }
    try:
        for p in (out_path, err_path, os.path.join(tmp, "stdin")):
            if os.path.exists(p):
                os.remove(p)
        os.rmdir(tmp)
    except OSError:
        pass
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--stdin", metavar="FILE", help="feed this file on stdin (streamed; may be huge or /dev/zero)")
    g.add_argument("--stdin-text", metavar="TEXT", help="feed this text on stdin (use --escapes for \\xNN, \\r, \\0)")
    g.add_argument("--stdin-closed", action="store_true", help="start the command with fd 0 closed")
    ap.add_argument("--escapes", action="store_true", help="interpret backslash escapes in --stdin-text")
    o = ap.add_mutually_exclusive_group()
    o.add_argument("--stdout-closed", action="store_true", help="start the command with fd 1 closed")
    o.add_argument("--stdout-full", action="store_true", help="stdout is /dev/full (every write fails with ENOSPC)")
    o.add_argument("--head-lines", type=int, metavar="N", help="read N lines of stdout then close the pipe (like | head -N)")
    ap.add_argument("--timeout", type=float, default=30.0, help="seconds before the process group is killed (default 30)")
    ap.add_argument("--kill-grace", type=float, default=2.0)
    ap.add_argument("--cwd", help="working directory for the command")
    ap.add_argument("--env", action="append", default=[], metavar="K=V", help="extra environment variable (repeatable)")
    ap.add_argument("--signal", metavar="SIG", help="send this signal (TERM, INT, HUP, ...) after --signal-after seconds")
    ap.add_argument("--signal-after", type=float, default=1.0)
    ap.add_argument("--signal-target", choices=["leader", "group"], default="leader",
                    help="leader = only the started process (what docker/systemd do); group = whole process group")
    ap.add_argument("--expect-exit", metavar="LIST", help="allowed exit codes, e.g. 0 or 0,2 or 1-2; others => unexpected_exit")
    ap.add_argument("--max-capture", type=int, default=4096, help="bytes of stdout/stderr kept in the JSON (default 4096)")
    ap.add_argument("--save-dir", help="directory for full <name>.stdout / <name>.stderr")
    ap.add_argument("--name", default="case", help="case name (used in file names and the JSON)")
    ap.add_argument("--out", help="write the JSON here instead of stdout")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="-- command and arguments")
    a = ap.parse_args(argv)
    cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    if not cmd:
        ap.error("missing command after --")
    stdin_bytes = None
    if a.stdin_text is not None:
        stdin_bytes = (codecs.escape_decode(a.stdin_text.encode("utf-8", "surrogateescape"))[0]
                       if a.escapes else a.stdin_text.encode("utf-8", "surrogateescape"))
    env = {}
    for kv in a.env:
        k, _, v = kv.partition("=")
        env[k] = v
    mode = "closed" if a.stdout_closed else "full" if a.stdout_full else "head" if a.head_lines else "capture"
    res = run_case(cmd, stdin_file=a.stdin, stdin_bytes=stdin_bytes, stdin_closed=a.stdin_closed,
                   stdout_mode=mode, head_lines=a.head_lines or 0, timeout=a.timeout, kill_grace=a.kill_grace,
                   cwd=a.cwd, env=env, send_signal=a.signal, signal_after=a.signal_after,
                   signal_target=a.signal_target, expect_exit=parse_exit_list(a.expect_exit),
                   max_capture=a.max_capture, save_dir=a.save_dir, name=a.name)
    text = json.dumps(res, indent=2, ensure_ascii=False)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print(f"{res['name']}: verdict={res['verdict']} exit={res['exit_code']} signal={res['signal']} "
              f"t={res['duration_s']}s rss={res['peak_rss_kb']}KB -> {a.out}", file=sys.stderr)
    else:
        print(text)
    return 0 if res["verdict"] == "ok" else 3


if __name__ == "__main__":
    sys.exit(main())
