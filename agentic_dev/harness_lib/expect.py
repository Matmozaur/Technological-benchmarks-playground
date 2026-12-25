"""Assertion helpers with informative failure messages.

Every helper raises ``AssertionError`` (→ the test is reported ``failed``) and
includes the subject's exit code, a clipped stdout/stderr and, for text
comparisons, a short diff — so a failure is diagnosable from acceptance.json alone.
"""
from __future__ import annotations

import difflib
import json as _json
from typing import Any, Iterable

from .subject import HttpResult, RunResult

__all__ = [
    "expect", "expect_eq", "expect_exit", "expect_ok", "expect_stdout", "expect_empty_stdout",
    "expect_stderr_nonempty", "expect_stderr_lines", "expect_json", "expect_no_crash",
    "expect_status", "diff_text",
]


def diff_text(expected: str, actual: str, max_lines: int = 40) -> str:
    """Unified diff (clipped) of two texts; line endings made visible."""
    exp = [line.replace("\r", "\\r") for line in expected.splitlines(keepends=True)]
    act = [line.replace("\r", "\\r") for line in actual.splitlines(keepends=True)]
    lines = list(difflib.unified_diff(exp, act, "expected", "actual", n=2))
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more diff lines)\n"]
    out = "".join(line if line.endswith("\n") else line + "\\ (no newline at end)\n" for line in lines)
    return out or "(texts differ only in ways difflib cannot show)"


def expect(cond: Any, message: str = "expectation failed") -> None:
    if not cond:
        raise AssertionError(message)


def expect_eq(actual: Any, expected: Any, what: str = "value") -> None:
    if actual != expected:
        a, e = repr(actual), repr(expected)
        if len(a) > 800:
            a = a[:800] + "..."
        if len(e) > 800:
            e = e[:800] + "..."
        raise AssertionError(f"{what}: expected {e}, got {a}")


def expect_exit(r: RunResult, code: int | Iterable[int], what: str = "") -> RunResult:
    """Exit code equals ``code`` (or is one of ``code``)."""
    codes = {code} if isinstance(code, int) else set(code)
    if r.timed_out or r.returncode not in codes:
        want = next(iter(codes)) if len(codes) == 1 else sorted(codes)
        why = "timed out" if r.timed_out else f"exit code {r.returncode}"
        raise AssertionError(f"{what + ': ' if what else ''}expected exit code {want}, got {why}\n{r.describe()}")
    return r


def expect_ok(r: RunResult, what: str = "") -> RunResult:
    return expect_exit(r, 0, what)


def expect_stdout(r: RunResult, expected: str | bytes, what: str = "stdout") -> RunResult:
    """stdout equals ``expected`` exactly (str compares decoded text, bytes compares raw bytes)."""
    if isinstance(expected, bytes):
        if r.stdout_bytes != expected:
            raise AssertionError(f"{what} differs (bytes)\n"
                                 + diff_text(expected.decode("utf-8", "replace"), r.stdout) + "\n" + r.describe())
    elif r.stdout != expected:
        raise AssertionError(f"{what} differs\n{diff_text(expected, r.stdout)}\nexit={r.returncode} "
                             f"stderr={r.stderr[:300]!r}")
    return r


def expect_empty_stdout(r: RunResult, what: str = "") -> RunResult:
    if r.stdout_bytes:
        raise AssertionError(f"{what + ': ' if what else ''}expected nothing on stdout, got "
                             f"{len(r.stdout_bytes)} bytes\n{r.describe()}")
    return r


def expect_stderr_nonempty(r: RunResult, what: str = "") -> RunResult:
    if not r.stderr.strip():
        raise AssertionError(f"{what + ': ' if what else ''}expected a message on stderr, got none\n{r.describe()}")
    return r


def expect_stderr_lines(r: RunResult, max_lines: int = 1, min_lines: int = 1, what: str = "") -> RunResult:
    """Number of non-blank stderr lines is within [min_lines, max_lines]."""
    lines = [ln for ln in r.stderr.splitlines() if ln.strip()]
    if not (min_lines <= len(lines) <= max_lines):
        raise AssertionError(f"{what + ': ' if what else ''}expected {min_lines}..{max_lines} non-blank stderr "
                             f"line(s), got {len(lines)}\n{r.describe()}")
    return r


def expect_json(r: RunResult | HttpResult, what: str = "") -> Any:
    """Parse stdout (RunResult) or the body (HttpResult) as JSON; AssertionError when invalid."""
    if isinstance(r, HttpResult):
        return r.json()
    try:
        return _json.loads(r.stdout_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise AssertionError(f"{what + ': ' if what else ''}stdout is not a single valid JSON document "
                             f"({e})\n{r.describe()}") from None


def expect_no_crash(r: RunResult, what: str = "") -> RunResult:
    """Not timed out and not terminated by a signal (rc < 0, or 128+N via the bash wrapper)."""
    if r.crashed:
        why = "timed out" if r.timed_out else f"exit code {r.returncode} (signal / crash)"
        raise AssertionError(f"{what + ': ' if what else ''}subject crashed: {why}\n{r.describe()}")
    return r


def expect_status(resp: HttpResult, status: int | Iterable[int], what: str = "") -> HttpResult:
    codes = {status} if isinstance(status, int) else set(status)
    if resp.status not in codes:
        want = next(iter(codes)) if len(codes) == 1 else sorted(codes)
        raise AssertionError(f"{what + ': ' if what else ''}expected HTTP {want}, got {resp.describe()}")
    return resp
