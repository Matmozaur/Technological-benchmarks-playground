"""Test registry and acceptance runner (writes ``acceptance.json``, ARCHITECTURE.md §6).

Test modules register tests with the :func:`test` decorator::

    from harness_lib import test, expect_exit

    @test("cli.count_basic", requirements=["FR-1"], tags=["functional"])
    def _(ctx):
        r = ctx.subject.run(["--top", "1"], stdin="a a b")
        expect_exit(r, 0)

Outcome rules: return normally → ``passed``; ``AssertionError`` → ``failed``
(message = assertion text); :func:`skip` → ``skipped``; any other exception, or
exceeding the test's ``timeout`` (watchdog) → ``errored``.
"""
from __future__ import annotations

import fnmatch
import importlib.util
import inspect
import json
import linecache
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from .subject import Subject, kill_all_live

__all__ = ["test", "skip", "SkipTest", "Context", "TestCase", "run_tests", "discover", "registry",
           "SCHEMA_VERSION", "VALID_TAGS"]

SCHEMA_VERSION = "1.0"
VALID_TAGS = ("functional", "edge_case", "invalid_input", "robustness", "concurrency", "security", "implied")
MESSAGE_LIMIT = 2000
DEFAULT_TIMEOUT = 60.0


class SkipTest(Exception):
    """Raised by :func:`skip`; the test is reported as ``skipped``."""


def skip(reason: str = "") -> None:
    """Skip the current test (e.g. a precondition of the environment is missing)."""
    raise SkipTest(reason)


@dataclass
class TestCase:
    id: str
    func: Callable
    requirements: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    timeout: float = DEFAULT_TIMEOUT
    module: str = ""
    file: str = ""
    duplicate_of: str | None = None


_REGISTRY: list[TestCase] = []
_reg_lock = threading.Lock()
_current_module = {"name": "", "file": ""}


def registry() -> list[TestCase]:
    """The tests registered so far (in registration order)."""
    return list(_REGISTRY)


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


def test(id: str, requirements: Iterable[str] | str | None = None, tags: Iterable[str] | str | None = None,
         timeout: float = DEFAULT_TIMEOUT) -> Callable[[Callable], Callable]:
    """Register a test. The decorated function takes ``ctx`` (or no argument)."""
    def deco(fn: Callable) -> Callable:
        with _reg_lock:
            tid = str(id)
            dup = None
            existing = {t.id for t in _REGISTRY}
            if tid in existing:
                dup = tid
                n = 2
                while f"{tid}~dup{n}" in existing:
                    n += 1
                tid = f"{tid}~dup{n}"
            _REGISTRY.append(TestCase(
                id=tid, func=fn, requirements=_as_list(requirements), tags=_as_list(tags),
                timeout=float(timeout), module=_current_module["name"] or getattr(fn, "__module__", ""),
                file=_current_module["file"] or getattr(getattr(fn, "__code__", None), "co_filename", ""),
                duplicate_of=dup,
            ))
        return fn
    return deco


class Context:
    """Per-test context passed to every test function."""

    def __init__(self, subject: Subject, tmpdir: Path, test_id: str, out_dir: Path | None = None):
        self.subject = subject
        self.tmpdir = tmpdir
        self.test_id = test_id
        self.out_dir = out_dir
        self.logs: list[str] = []

    def log(self, msg: Any) -> None:
        """Append a line to this test's log (written to acceptance.log)."""
        self.logs.append(str(msg))

    def path(self, name: str) -> Path:
        """Path inside this test's fresh temp dir (parent dirs created)."""
        p = self.tmpdir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def write(self, name: str, data: bytes | str) -> Path:
        """Write ``data`` to ``tmpdir/name`` and return the path."""
        p = self.path(name)
        if isinstance(data, str):
            data = data.encode("utf-8")
        p.write_bytes(data)
        return p

    def run(self, args=None, stdin=None, timeout: float = 30, env=None, cwd=None, **kw):
        """Shortcut for ``ctx.subject.run`` (logs the invocation summary)."""
        r = self.subject.run(args, stdin=stdin, timeout=timeout, env=env, cwd=cwd, **kw)
        self.log(f"run {r.args!r} -> exit {r.returncode}{' (timeout)' if r.timed_out else ''} "
                 f"in {r.duration_s:.3f}s, stdout {len(r.stdout_bytes)}B, stderr {len(r.stderr_bytes)}B")
        return r

    def server(self, **kw):
        """Shortcut for ``ctx.subject.server`` (context manager)."""
        return self.subject.server(**kw)


# ----------------------------------------------------------------- discovery
def _forget_modules(mdir: Path) -> None:
    """Remove ``mdir`` from sys.path and forget modules imported from it, so a later
    run in the same process (e.g. unit tests) does not reuse stale helpers."""
    prefix = str(mdir) + os.sep
    for name, m in list(sys.modules.items()):
        mf = getattr(m, "__file__", None) or ""
        if name.startswith("harness_tests.") or (mf and os.path.abspath(mf).startswith(prefix)):
            sys.modules.pop(name, None)
    while str(mdir) in sys.path:
        sys.path.remove(str(mdir))


def _module_files(modules_dir: Path) -> list[Path]:
    if not modules_dir.is_dir():
        return []
    return sorted(p for p in modules_dir.iterdir()
                  if p.is_file() and p.suffix == ".py" and not p.name.startswith("_"))


def discover(modules_dir: str | os.PathLike) -> tuple[list[TestCase], list[dict]]:
    """Import every ``*.py`` (not starting with ``_``) in ``modules_dir``, sorted by name.

    Returns ``(tests, import_errors)``; each import error is an ``acceptance.json``
    test entry (``import:<module>``, status ``errored``). Clears the registry first.
    """
    mdir = Path(modules_dir).resolve()
    with _reg_lock:
        _REGISTRY.clear()
    errors: list[dict] = []
    if str(mdir) not in sys.path:
        # stays on sys.path so tests can import helpers (e.g. _common.py) lazily;
        # run_tests() removes it again when it is done
        sys.path.insert(0, str(mdir))
    for f in _module_files(mdir):
        modname = f"harness_tests.{f.stem}"
        _current_module.update(name=modname, file=str(f))
        try:
            spec = importlib.util.spec_from_file_location(modname, f)
            if spec is None or spec.loader is None:
                raise ImportError(f"cannot load {f}")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[modname] = mod
            spec.loader.exec_module(mod)
        except BaseException as e:  # noqa: BLE001 - a broken module must not stop discovery
            if isinstance(e, KeyboardInterrupt):
                raise
            sys.modules.pop(modname, None)
            with _reg_lock:  # drop half-registered tests of the broken module
                _REGISTRY[:] = [t for t in _REGISTRY if t.module != modname]
            errors.append(_entry(f"import:{f.stem}", [], [], "errored", 0.0,
                                 _format_error(e, mdir, prefix=f"failed to import {f.name}")))
        finally:
            _current_module.update(name="", file="")
    return registry(), errors


# -------------------------------------------------------------------- output
def _truncate(msg: str, limit: int = MESSAGE_LIMIT) -> str:
    if len(msg) <= limit:
        return msg
    keep_head = limit // 2
    keep_tail = limit - keep_head - 40
    return msg[:keep_head] + f"\n...[{len(msg) - keep_head - keep_tail} chars truncated]...\n" + msg[-keep_tail:]


def _entry(tid: str, reqs: list[str], tags: list[str], status: str, duration: float, message: str) -> dict:
    return {"id": tid, "requirements": list(reqs), "tags": list(tags), "status": status,
            "duration_s": round(float(duration), 3), "message": _truncate(message or "")}


def _format_error(e: BaseException, mdir: Path | None, prefix: str = "") -> str:
    tb = "".join(traceback.format_exception(type(e), e, e.__traceback__))
    head = f"{prefix + ': ' if prefix else ''}{type(e).__name__}: {e}"
    tail = tb[-(MESSAGE_LIMIT - min(len(head), 600) - 20):]
    return f"{head[:600]}\n{tail}"


def _assert_location(e: BaseException, files: set[str]) -> str:
    """'<source line> (file:line)' of the innermost frame in a test file."""
    best = None
    for fs in traceback.extract_tb(e.__traceback__):
        if fs.filename in files:
            best = fs
    if best is None:
        tbs = traceback.extract_tb(e.__traceback__)
        best = tbs[-1] if tbs else None
    if best is None:
        return ""
    line = (best.line or linecache.getline(best.filename, best.lineno or 0)).strip()
    return f"{line} ({Path(best.filename).name}:{best.lineno})"


def _summary(entries: list[dict], duration: float) -> dict:
    counts = {s: 0 for s in ("passed", "failed", "errored", "skipped")}
    for t in entries:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    return {"schema_version": SCHEMA_VERSION, "total": len(entries), "passed": counts["passed"],
            "failed": counts["failed"], "errored": counts["errored"], "skipped": counts["skipped"],
            "duration_s": round(duration, 3), "tests": entries}


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


# -------------------------------------------------------------------- runner
def _run_one(tc: TestCase, subject: Subject, out_dir: Path, files: set[str], log_lines: list[str]) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="harness-test-"))
    ctx = Context(subject, tmp, tc.id, out_dir)
    outcome: dict[str, Any] = {}

    def target() -> None:
        try:
            try:
                nparams = len(inspect.signature(tc.func).parameters)
            except (TypeError, ValueError):
                nparams = 1
            tc.func(ctx) if nparams else tc.func()
            outcome["status"] = "passed"
        except SkipTest as e:
            outcome.update(status="skipped", message=str(e) or "skipped")
        except AssertionError as e:
            msg = str(e).strip()
            loc = _assert_location(e, files)
            if not msg:
                msg = f"assertion failed: {loc}" if loc else "assertion failed"
            elif loc:
                msg = f"{msg}\n(at {loc})"
            outcome.update(status="failed", message=msg,
                           tb="".join(traceback.format_exception(type(e), e, e.__traceback__)))
        except BaseException as e:  # noqa: BLE001
            outcome.update(status="errored", message=_format_error(e, None),
                           tb="".join(traceback.format_exception(type(e), e, e.__traceback__)))

    t0 = time.monotonic()
    th = threading.Thread(target=target, name=f"test:{tc.id}", daemon=True)
    th.start()
    th.join(tc.timeout)
    duration = time.monotonic() - t0
    if th.is_alive():
        killed = kill_all_live()
        th.join(1.0)  # let the test thread unwind after its subject was killed
        # a fresh dict: the abandoned thread may still write into ``outcome``
        result = {"status": "errored",
                  "message": f"test timed out after {tc.timeout:g}s (watchdog); killed {killed} live "
                             "subject process group(s)"}
    else:
        result = dict(outcome)
    status = result.get("status", "errored")
    message = result.get("message", "" if status == "passed" else "test produced no outcome")
    if tc.duplicate_of:
        status, message = "errored", f"duplicate test id {tc.duplicate_of!r} (renamed to {tc.id!r}); fix the harness"
    log_lines.append(f"=== {tc.id} [{status}] {duration:.3f}s  requirements={tc.requirements} tags={tc.tags}")
    log_lines.extend(f"    {ln}" for ln in ctx.logs)
    if status != "passed" and message:
        log_lines.extend(f"  | {ln}" for ln in message.splitlines())
    if result.get("tb") and status == "errored":
        log_lines.extend(f"  ! {ln}" for ln in result["tb"].splitlines())
    shutil.rmtree(tmp, ignore_errors=True)
    return _entry(tc.id, tc.requirements, tc.tags, status, duration, message)


def run_tests(out_dir: str | os.PathLike, modules_dir: str | os.PathLike, subject_dir: str | os.PathLike,
              pattern: str | None = None, tags: Iterable[str] | None = None,
              kind: str | None = None) -> dict:
    """Discover and run every test, write ``<out_dir>/acceptance.json`` (+ ``acceptance.log``).

    Never raises (except KeyboardInterrupt after writing): import failures become
    ``import:<module>`` errored entries, an empty test dir an errored ``discovery``
    entry. The file is rewritten after every test, with not-yet-run tests listed
    as errored, so a harness killed half-way still leaves a consistent result.
    ``pattern`` (fnmatch on the id) and ``tags`` filter the tests to run.
    Returns the acceptance dict.
    """
    out = Path(out_dir).resolve()
    t0 = time.monotonic()
    log_lines: list[str] = []
    entries: list[dict] = []
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    try:
        subject = Subject(subject_dir, kind=kind)
        log_lines.append(f"subject: {subject.dir} kind={subject.kind} run={subject.run_script}"
                         + (f" (delivery.json: {subject.delivery_error})" if subject.delivery_error else ""))
        tests, import_errors = discover(modules_dir)
        if pattern:
            tests = [t for t in tests if fnmatch.fnmatchcase(t.id, pattern) or pattern in t.id]
        if tags:
            want = set(tags)
            tests = [t for t in tests if want & set(t.tags)]
        entries = list(import_errors)
        if not tests and not import_errors:
            entries.append(_entry("discovery", [], [], "errored", 0.0,
                                  f"no tests found in {Path(modules_dir).resolve()}"))
        files = {t.file for t in tests}
        pending = [_entry(t.id, t.requirements, t.tags, "errored", 0.0,
                          "not run: the harness was interrupted before this test ran") for t in tests]
        base = len(entries)
        entries.extend(pending)
        _write_json(out / "acceptance.json", _summary(entries, time.monotonic() - t0))
        for i, tc in enumerate(tests):
            entries[base + i] = _run_one(tc, subject, out, files, log_lines)
            _write_json(out / "acceptance.json", _summary(entries, time.monotonic() - t0))
    except KeyboardInterrupt:
        kill_all_live()
        log_lines.append("interrupted")
        _safe_finish(out, entries, t0, log_lines)
        raise
    except BaseException as e:  # noqa: BLE001 - never raise
        entries.append(_entry("harness:runner", [], [], "errored", 0.0, _format_error(e, None, "runner crashed")))
        log_lines.append(traceback.format_exc())
    finally:
        try:
            _forget_modules(Path(modules_dir).resolve())
        except Exception:
            pass
    return _safe_finish(out, entries, t0, log_lines)


def _safe_finish(out: Path, entries: list[dict], t0: float, log_lines: list[str]) -> dict:
    result = _summary(entries, time.monotonic() - t0)
    try:
        _write_json(out / "acceptance.json", result)
    except OSError as e:
        print(f"harness_lib: cannot write {out / 'acceptance.json'}: {e}", file=sys.stderr)
    try:
        with open(out / "acceptance.log", "w", encoding="utf-8") as f:
            f.write("\n".join(log_lines) + "\n")
            f.write(f"--- {result['passed']}/{result['total']} passed, {result['failed']} failed, "
                    f"{result['errored']} errored, {result['skipped']} skipped in {result['duration_s']}s\n")
    except OSError:
        pass
    return result
